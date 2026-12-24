import asyncio
import ctypes
import socket
import struct
import threading
import time
import tomllib
from pathlib import Path

import pytest
from asyncua import Server as UaServer
from asyncua import ua
from asyncua.crypto.cert_gen import setup_self_signed_certificate
from cryptography.x509.oid import ExtendedKeyUsageOID
from pymodbus.datastore import ModbusDeviceContext, ModbusSequentialDataBlock, ModbusServerContext
from pymodbus.server import ModbusTcpServer
from snap7.server import Server as S7Server
from snap7.type import SrvArea

from plc_gateway.config import GatewayConfig
from plc_gateway.gateway import Gateway, ReadRequest


def local_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def read(config, *tags):
    gateway = Gateway(GatewayConfig.model_validate({"controllers": {"test": config}}))
    return gateway.read(ReadRequest(controller="test", tags=list(tags))).tags


def test_siemens_s7_against_local_server():
    port = local_port()
    area = (ctypes.c_ubyte * 16)()
    area[0] = 4
    area[2:4] = struct.pack(">H", 1450)
    server = S7Server()
    server.register_area(SrvArea.DB, 10, area)
    try:
        server.start_to("127.0.0.1", port)
        rows = read({
            "brand": "siemens", "protocol": "s7", "host": "127.0.0.1", "port": port,
            "tags": {
                "running": {"db": 10, "offset": 0, "type": "bool", "bit": 2},
                "speed": {"db": 10, "offset": 2, "type": "uint16"},
                "missing": {"db": 11, "offset": 0, "type": "uint8"},
            },
        }, "running", "speed", "missing")
        assert [row.value for row in rows] == [True, 1450, None]
        assert rows[-1].error == "s7_read_failed"
    finally:
        server.stop()
        server.destroy()


def delayed_link(target_port, reply, delay):
    """Forward one TCP session and hold back the numbered reply."""
    listener = socket.create_server(("127.0.0.1", 0))

    def serve():
        client, _ = listener.accept()
        listener.close()
        plc = socket.create_connection(("127.0.0.1", target_port))

        def pump(source, sink, held=None):
            count = 0
            try:
                while data := source.recv(4096):
                    count += 1
                    if count == held:
                        time.sleep(delay)
                    sink.sendall(data)
            except OSError:
                pass
            finally:
                source.close()
                sink.close()

        threading.Thread(target=pump, args=(client, plc), daemon=True).start()
        pump(plc, client, reply)

    threading.Thread(target=serve, daemon=True).start()
    return listener.getsockname()[1]


def test_s7_late_reply_is_not_assigned_to_the_next_tag():
    port = local_port()
    area = (ctypes.c_ubyte * 4)(10, 11, 12, 13)
    server = S7Server()
    server.register_area(SrvArea.DB, 1, area)
    try:
        server.start_to("127.0.0.1", port)
        # Replies 1 and 2 complete the ISO connection and PDU negotiation.
        rows = read({
            "brand": "siemens", "protocol": "s7", "host": "127.0.0.1", "timeout": 0.3,
            "port": delayed_link(port, reply=4, delay=0.5),
            "tags": {f"b{i}": {"db": 1, "offset": i, "type": "uint8"} for i in range(4)},
        }, "b0", "b1", "b2", "b3")
        assert [row.value for row in rows] == [10, None, None, None]
        assert {row.error for row in rows[1:]} == {"s7_read_failed"}
    finally:
        server.stop()
        server.destroy()


def test_modbus_timeout_ends_the_request():
    listener = socket.create_server(("127.0.0.1", 0))
    try:
        start = time.monotonic()
        rows = read({
            "brand": "abb", "protocol": "modbus-tcp", "host": "127.0.0.1",
            "port": listener.getsockname()[1], "timeout": 0.3,
            "tags": {f"r{i}": {"address": i} for i in range(16)},
        }, *(f"r{i}" for i in range(16)))
        assert time.monotonic() - start < 2
        assert {row.error for row in rows} == {"modbus_read_failed"}
    finally:
        listener.close()


@pytest.mark.parametrize(("unit_id", "valid"), [(0, False), (247, True), (248, False), (255, True)])
def test_modbus_unit_id_accepts_direct_tcp_servers(unit_id, valid):
    config = {"controllers": {"plc": {
        "brand": "abb", "protocol": "modbus-tcp", "host": "127.0.0.1",
        "unit_id": unit_id, "tags": {"speed": {"address": 0}},
    }}}
    if valid:
        GatewayConfig.model_validate(config)
    else:
        with pytest.raises(ValueError):
            GatewayConfig.model_validate(config)


def test_abb_modbus_against_local_server():
    async def verify():
        port = local_port()
        device = ModbusDeviceContext(
            ir=ModbusSequentialDataBlock(1, [0x4050, 0]),
            hr=ModbusSequentialDataBlock(1, [0x5678, 0x1234]),
        )
        server = ModbusTcpServer(
            ModbusServerContext(devices={7: device}, single=False), address=("127.0.0.1", port),
        )
        await server.serve_forever(background=True)
        try:
            rows = await asyncio.to_thread(read, {
                "brand": "abb", "protocol": "modbus-tcp",
                "host": "127.0.0.1", "port": port, "unit_id": 7,
                "tags": {
                    "pressure": {"address": 0, "table": "input", "type": "float32"},
                    "counter": {"address": 0, "type": "uint32", "word_order": "little"},
                    "missing": {"address": 20},
                },
            }, "pressure", "counter", "missing")
            assert [row.value for row in rows] == [3.25, 0x12345678, None]
            assert rows[-1].error == "modbus_read_failed"
        finally:
            await server.shutdown()

    asyncio.run(verify())


def test_abb_vsd_example_reads_ac500_telemetry_buffer():
    async def verify():
        example = Path(__file__).parents[1] / "examples" / "abb_ac500_vsd" / "config.toml"
        with example.open("rb") as file:
            target = tomllib.load(file)["controllers"]["abb-vsd-via-ac500"]
        port = local_port()
        target.update(host="127.0.0.1", port=port)

        device = ModbusDeviceContext(
            hr=ModbusSequentialDataBlock(101, [0x8001, 0xF830, 6400, 1]),
        )
        server = ModbusTcpServer(
            ModbusServerContext(devices={target["unit_id"]: device}, single=False),
            address=("127.0.0.1", port),
        )
        await server.serve_forever(background=True)
        try:
            aliases = ("status_word", "actual1_raw", "actual2_raw", "rx_valid")
            rows = await asyncio.to_thread(read, target, *aliases)
            assert [row.value for row in rows] == [0x8001, -2000, 6400, 1]
            assert all(row.status == "ok" for row in rows)
            device.setValues(3, target["tags"]["rx_valid"]["address"], [0])
            rows = await asyncio.to_thread(read, target, "rx_valid")
            assert rows[0].value == 0
        finally:
            await server.shutdown()

    asyncio.run(verify())


@pytest.mark.parametrize("secure", [False, True])
def test_opcua_against_local_server(tmp_path, secure):
    async def verify():
        endpoint = f"opc.tcp://127.0.0.1:{local_port()}/plc"
        server = UaServer()
        await server.init()
        server.set_endpoint(endpoint)
        options = {}
        if secure:
            server_key = tmp_path / "server.pem"
            server_cert = tmp_path / "server.der"
            client_key = tmp_path / "client.pem"
            client_cert = tmp_path / "client.der"
            await setup_self_signed_certificate(
                server_key, server_cert, server.get_application_uri(), "localhost",
                [ExtendedKeyUsageOID.SERVER_AUTH], {"commonName": "Gateway test server"},
            )
            await setup_self_signed_certificate(
                client_key, client_cert, "urn:example.org:FreeOpcUa:opcua-asyncio", "localhost",
                [ExtendedKeyUsageOID.CLIENT_AUTH], {"commonName": "Gateway test client"},
            )
            await server.load_certificate(server_cert)
            await server.load_private_key(server_key)
            server.set_security_policy([ua.SecurityPolicyType.Basic256Sha256_SignAndEncrypt])
            options["security"] = {
                "certificate": str(client_cert), "private_key": str(client_key),
                "server_certificate": str(server_cert),
            }
        ns = await server.register_namespace("urn:dummvinci:gateway:test")
        node = await server.nodes.objects.add_variable(ns, "Batch", 42)
        held = await server.nodes.objects.add_variable(ns, "Held", 7)
        async with server:
            await server.write_attribute_value(held.nodeid, ua.DataValue(
                ua.Variant(7), StatusCode_=ua.StatusCode(ua.StatusCodes.UncertainLastUsableValue),
            ))
            rows = await asyncio.to_thread(read, {
                "brand": "abb", "protocol": "opc-ua", "endpoint": endpoint,
                "tags": {"batch": node.nodeid.to_string(), "missing": f"ns={ns};s=absent",
                         "held": held.nodeid.to_string()},
                **options,
            }, "batch", "missing", "held")
        assert rows[0].value == 42
        assert rows[0].source_timestamp
        assert rows[0].source_timestamp.utcoffset().total_seconds() == 0
        assert rows[1].error == "opc_ua_bad_value"
        assert rows[2].error == "opc_ua_uncertain_value"
        assert rows[2].value is None

    asyncio.run(verify())
