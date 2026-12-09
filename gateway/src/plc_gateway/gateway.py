"""Shared gateway for REST, MCP and CLI."""

import logging
from math import isfinite
from datetime import UTC, date, datetime, time, timedelta
from threading import Lock
from uuid import UUID

from pydantic import BaseModel, Field, JsonValue

from . import connectors
from .config import Alias, GatewayConfig

logger = logging.getLogger(__name__)


class ReadRequest(BaseModel):
    controller: Alias
    tags: list[Alias] = Field(min_length=1, max_length=32)


class ControllerInfo(BaseModel):
    id: str
    brand: str
    protocol: str
    simulated: bool
    tags: list[str]


class TagValue(BaseModel):
    tag: str
    status: str
    value: JsonValue = None
    error: str | None = None
    source_timestamp: datetime | None = None


class ReadResult(BaseModel):
    controller: str
    protocol: str
    simulated: bool
    completed_at: datetime
    tags: list[TagValue]


class GatewayError(Exception):
    def __init__(self, code: str, message: str, status: int):
        super().__init__(message)
        self.code = code
        self.status = status


def normalized_reading(alias: str, reading: connectors.Reading) -> TagValue:
    if reading.error:
        return TagValue(tag=alias, status="error", error=reading.error)
    try:
        return TagValue(
            tag=alias, status="ok", value=normalize_value(reading.value),
            source_timestamp=reading.source_timestamp,
        )
    except (TypeError, ValueError, RecursionError):
        return TagValue(tag=alias, status="error", error="unsupported_value")


def normalize_value(value) -> JsonValue:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float) and isfinite(value):
        return value
    if isinstance(value, (bytes, bytearray)):
        return {"encoding": "hex", "data": value.hex()}
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, timedelta):
        return {"unit": "seconds", "value": value.total_seconds()}
    if isinstance(value, (list, tuple)):
        return [normalize_value(item) for item in value]
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return {key: normalize_value(item) for key, item in value.items()}
    raise TypeError("unsupported PLC tag value")


class Gateway:
    def __init__(self, config: GatewayConfig):
        self.config = config
        self.locks = {name: Lock() for name in config.controllers}

    def list_controllers(self) -> list[ControllerInfo]:
        return [
            ControllerInfo(
                id=name, brand=target.brand, protocol=target.protocol,
                simulated=target.protocol == "demo", tags=sorted(target.tags),
            )
            for name, target in self.config.controllers.items()
        ]

    def read(self, request: ReadRequest) -> ReadResult:
        controller, tags = request.controller, request.tags
        target = self.config.controllers.get(controller)
        if target is None:
            raise GatewayError("unknown_controller", "Controller is not configured.", 404)
        unknown = sorted(set(tags) - target.tags.keys())
        if unknown:
            raise GatewayError("unknown_tag", f"Unknown tag aliases: {', '.join(unknown)}", 404)
        if len(set(tags)) != len(tags):
            raise GatewayError("duplicate_tag", "Each tag alias must appear once.", 422)

        lock = self.locks[controller]
        if not lock.acquire(blocking=False):
            raise GatewayError("controller_busy", "A read is already running for this controller.", 429)
        try:
            values = connectors.read(target, tags)
            if len(values) != len(tags):
                raise connectors.ConnectionFailed
        except Exception as exc:
            # PLC addresses and authentication details stay out of client responses.
            logger.warning("Read failed for %s (%s): %s", controller, target.protocol, type(exc).__name__)
            raise GatewayError("controller_unavailable", "PLC connection or read failed.", 502) from None
        finally:
            lock.release()

        return ReadResult(
            controller=controller, protocol=target.protocol, simulated=target.protocol == "demo",
            completed_at=datetime.now(UTC),
            tags=[normalized_reading(alias, value) for alias, value in zip(tags, values, strict=True)],
        )
