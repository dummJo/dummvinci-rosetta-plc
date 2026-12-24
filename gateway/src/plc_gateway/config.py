"""Operator-owned configuration for PLC connections and tag aliases."""

import tomllib
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

Alias = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
Port = Annotated[int, Field(ge=1, le=65535)]
Brand = Literal["siemens", "abb", "rockwell"]
Scalar = str | int | float | bool


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Target(Settings):
    brand: Brand
    timeout: float = Field(default=3, gt=0, le=30)


class Demo(Target):
    protocol: Literal["demo"]
    tags: dict[Alias, Scalar] = Field(min_length=1)


class S7Tag(Settings):
    db: int = Field(ge=1, le=65535)
    offset: int = Field(ge=0, le=2_097_148)
    type: Literal["bool", "uint8", "int16", "uint16", "int32", "uint32", "float32"]
    bit: int | None = Field(default=None, ge=0, le=7)

    @model_validator(mode="after")
    def validate_bit(self):
        if (self.type == "bool") != (self.bit is not None):
            raise ValueError("bit is required for bool and is only valid for bool")
        return self


class S7(Target):
    brand: Literal["siemens"]
    protocol: Literal["s7"]
    host: Name
    port: Port = 102
    rack: int = Field(default=0, ge=0, le=7)
    slot: int = Field(default=1, ge=0, le=31)
    tags: dict[Alias, S7Tag] = Field(min_length=1)


class ModbusTag(Settings):
    table: Literal["holding", "input"] = "holding"
    address: int = Field(ge=0, le=65535)
    type: Literal["int16", "uint16", "int32", "uint32", "float32"] = "uint16"
    word_order: Literal["big", "little"] = "big"

    @model_validator(mode="after")
    def validate_address(self):
        if self.type in ("int32", "uint32", "float32") and self.address == 65535:
            raise ValueError("32-bit values need two consecutive registers")
        return self


class Modbus(Target):
    brand: Literal["abb"]
    protocol: Literal["modbus-tcp"]
    host: Name
    port: Port = 502
    unit_id: int = Field(default=1, ge=1, le=255)
    tags: dict[Alias, ModbusTag] = Field(min_length=1)

    @field_validator("unit_id")
    @classmethod
    def validate_unit_id(cls, unit_id: int) -> int:
        if 247 < unit_id < 255:
            raise ValueError("use 1 to 247, or 255 for a server addressed directly over TCP")
        return unit_id


class OpcUaSecurity(Settings):
    certificate: Name
    private_key: Name
    server_certificate: Name


class OpcUa(Target):
    brand: Literal["abb", "siemens"]
    protocol: Literal["opc-ua"]
    endpoint: Name
    security: OpcUaSecurity | None = None
    username: Name | None = None
    password_env: Name | None = None
    tags: dict[Alias, Name] = Field(min_length=1)

    @field_validator("endpoint")
    @classmethod
    def validate_endpoint(cls, endpoint: str) -> str:
        parsed = urlsplit(endpoint)
        if parsed.scheme != "opc.tcp" or not parsed.hostname or parsed.username is not None:
            raise ValueError("use an opc.tcp endpoint without embedded credentials")
        if parsed.port is None or parsed.port == 0 or parsed.query or parsed.fragment:
            raise ValueError("OPC UA endpoint requires a port and accepts no query or fragment")
        return endpoint

    @model_validator(mode="after")
    def validate_auth(self):
        if self.username is not None or self.password_env is not None:
            if not (self.username and self.password_env and self.security):
                raise ValueError("OPC UA credentials require username, password_env and security")
        return self


class Logix(Target):
    brand: Literal["rockwell"]
    protocol: Literal["cip"]
    path: Name
    tags: dict[Alias, Name] = Field(min_length=1)


Connection = Annotated[Demo | S7 | Modbus | OpcUa | Logix, Field(discriminator="protocol")]


class GatewayConfig(Settings):
    controllers: dict[Alias, Connection] = Field(min_length=1)

    @property
    def demo_only(self) -> bool:
        return all(isinstance(target, Demo) for target in self.controllers.values())


def load_config(path: Path) -> GatewayConfig:
    with path.open("rb") as config_file:
        return GatewayConfig.model_validate(tomllib.load(config_file))
