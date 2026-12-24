"""Read-only adapters. All addresses and routes come from local configuration."""

import os
import struct
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .config import Connection, Demo, Logix, Modbus, OpcUa, S7

NUMBER_FORMATS = {
    "uint8": ">B",
    "int16": ">h",
    "uint16": ">H",
    "int32": ">i",
    "uint32": ">I",
    "float32": ">f",
}


class ConnectionFailed(Exception):
    pass


@dataclass(frozen=True)
class Reading:
    value: Any = None
    error: str | None = None
    source_timestamp: datetime | None = None


@contextmanager
def s7_session(target: S7):
    from snap7.client import Client
    from snap7.type import Parameter

    client = Client()
    milliseconds = max(1, int(target.timeout * 1000))
    try:
        client.set_param(Parameter.PingTimeout, milliseconds)
        client.set_param(Parameter.SendTimeout, milliseconds)
        client.set_param(Parameter.RecvTimeout, milliseconds)
        client.connect(target.host, target.rack, target.slot, target.port)
        yield client
    finally:
        with suppress(Exception):
            client.disconnect()
        with suppress(Exception):
            client.destroy()


def read_s7(target: S7, tags: list[str]) -> list[Reading]:
    result = []
    with s7_session(target) as client:
        for alias in tags:
            tag = target.tags[alias]
            try:
                if tag.type == "bool":
                    data = client.db_read(tag.db, tag.offset, 1)
                    value = bool(data[0] & (1 << tag.bit))
                else:
                    fmt = NUMBER_FORMATS[tag.type]
                    data = client.db_read(tag.db, tag.offset, struct.calcsize(fmt))
                    value = struct.unpack(fmt, data)[0]
                result.append(Reading(value))
            except (RuntimeError, struct.error, IndexError):
                result.append(Reading(error="s7_read_failed"))
                # The low 20 bits hold TCP and ISO errors. Snap7 does not match replies to
                # requests, so after a timeout the next read can return the late value.
                if client.get_last_error() & 0xFFFFF:
                    break
    return result + [Reading(error="s7_read_failed")] * (len(tags) - len(result))


def read_modbus(target: Modbus, tags: list[str]) -> list[Reading]:
    from pymodbus.client import ModbusTcpClient
    from pymodbus.exceptions import ModbusException

    result = []
    client = ModbusTcpClient(target.host, port=target.port, timeout=target.timeout, retries=0)
    try:
        if not client.connect():
            raise ConnectionFailed
        for alias in tags:
            tag = target.tags[alias]
            fmt = NUMBER_FORMATS[tag.type]
            count = struct.calcsize(fmt) // 2
            read = client.read_holding_registers if tag.table == "holding" else client.read_input_registers
            try:
                response = read(tag.address, count=count, device_id=target.unit_id)
                if response.isError() or len(response.registers) != count:
                    result.append(Reading(error="modbus_read_failed"))
                    continue
                words = response.registers
                if tag.word_order == "little":
                    words = words[::-1]
                data = struct.pack(f">{count}H", *words)
                result.append(Reading(struct.unpack(fmt, data)[0]))
            except (ModbusException, OSError):
                # A lost link would otherwise hold the controller lock for one timeout per tag.
                break
    finally:
        client.close()
    return result + [Reading(error="modbus_read_failed")] * (len(tags) - len(result))


def read_opcua(target: OpcUa, tags: list[str]) -> list[Reading]:
    from asyncua import ua
    from asyncua.crypto.security_policies import SecurityPolicyBasic256Sha256
    from asyncua.sync import Client

    password = None
    if target.username:
        password = os.environ.get(target.password_env)
        if not password:
            raise ConnectionFailed

    client = Client(target.endpoint, timeout=target.timeout)
    try:
        if config := target.security:
            client.set_security(
                SecurityPolicyBasic256Sha256,
                config.certificate,
                config.private_key,
                server_certificate=config.server_certificate,
                mode=ua.MessageSecurityMode.SignAndEncrypt,
            )
        if password is not None:
            client.set_user(target.username)
            client.set_password(password)
        client.connect()
        nodes = [client.get_node(target.tags[alias]) for alias in tags]
        values = client.read_attributes(nodes, ua.AttributeIds.Value)
        return [
            Reading(item.Value.Value, source_timestamp=item.SourceTimestamp)
            if item.StatusCode.is_good() and item.Value is not None
            else Reading(error="opc_ua_uncertain_value" if item.StatusCode.is_uncertain() else "opc_ua_bad_value")
            for item in values
        ]
    finally:
        with suppress(Exception):
            client.disconnect()


def read_logix(target: Logix, tags: list[str]) -> list[Reading]:
    from pycomm3 import LogixDriver

    names = [target.tags[alias] for alias in tags]
    program_scope = any(name.lower().startswith("program:") for name in target.tags.values())
    client = LogixDriver(target.path, init_program_tags=program_scope)
    client.socket_timeout = target.timeout
    try:
        if not client.open():
            raise ConnectionFailed
        reply = client.read(*names)
        items = [reply] if len(names) == 1 else reply
        return [
            Reading(item.value) if item.error is None else Reading(error="cip_read_failed")
            for item in items
        ]
    finally:
        with suppress(Exception):
            client.close()


def read(target: Connection, tags: list[str]) -> list[Reading]:
    match target:
        case Demo():
            return [Reading(target.tags[alias]) for alias in tags]
        case S7():
            return read_s7(target, tags)
        case Modbus():
            return read_modbus(target, tags)
        case OpcUa():
            return read_opcua(target, tags)
        case Logix():
            return read_logix(target, tags)
