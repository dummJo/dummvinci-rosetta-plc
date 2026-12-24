import asyncio
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pycomm3 import Tag

from plc_gateway.config import GatewayConfig, load_config
from plc_gateway.connectors import Reading
from plc_gateway.gateway import Gateway, ReadRequest, normalized_reading
from plc_gateway.rest import create_app

ROOT = Path(__file__).resolve().parents[1]


def wire(model):
    """Read SDK results by protocol field name. MCP SDK 1.x and 2.x name the attributes differently."""
    return model.model_dump(mode="json", by_alias=True)


def test_api_demo():
    client = TestClient(create_app(Gateway(load_config(ROOT / "config.demo.toml"))))
    assert [item["brand"] for item in client.get("/v1/controllers").json()] == [
        "siemens", "abb", "rockwell",
    ]
    response = client.post("/v1/read", json={
        "controller": "siemens-demo", "tags": ["running", "speed_rpm"],
    })
    assert response.status_code == 200
    assert response.json()["simulated"]
    assert [row["value"] for row in response.json()["tags"]] == [True, 1450]


def test_api_unknown_tag_and_busy_do_not_contact_device():
    gateway = Gateway(load_config(ROOT / "config.demo.toml"))
    client = TestClient(create_app(gateway))
    with patch("plc_gateway.connectors.read") as read:
        response = client.post("/v1/read", json={"controller": "abb-demo", "tags": ["unknown"]})
        assert response.status_code == 404
        assert response.json()["error"] == "unknown_tag"
        with gateway.locks["abb-demo"]:
            response = client.post("/v1/read", json={"controller": "abb-demo", "tags": ["running"]})
            assert response.status_code == 429
        response = client.post("/v1/read", json={"controller": "abb-demo", "tags": ["running"] * 2})
        assert response.status_code == 422
        read.assert_not_called()


def test_real_api_requires_token():
    config = load_config(ROOT / "config.example.toml")
    with pytest.raises(ValueError, match="PLC_GATEWAY_API_TOKEN"):
        create_app(Gateway(config))
    client = TestClient(create_app(Gateway(config), "test-secret"))
    assert client.get("/v1/controllers").status_code == 401
    assert client.get("/v1/controllers", headers={"Authorization": "Bearer test-secret"}).status_code == 200


def test_opcua_rejects_cleartext_credentials():
    with pytest.raises(ValueError, match="OPC UA credentials require"):
        GatewayConfig.model_validate({"controllers": {"opc": {
            "protocol": "opc-ua", "brand": "siemens", "endpoint": "opc.tcp://localhost:4840",
            "username": "reader", "password_env": "PLC_TEST_PASSWORD", "tags": {"speed": "ns=2;i=3"},
        }}})


def test_rockwell_driver_contract_and_partial_result():
    gateway = Gateway(load_config(ROOT / "config.example.toml"))
    with patch("pycomm3.LogixDriver") as driver:
        session = driver.return_value
        session.open.return_value = True
        session.read.return_value = [
            Tag("MotorRunning", True, "BOOL", None),
            Tag("Program:MainProgram.BatchCount", None, None, "Access denied"),
        ]
        result = gateway.read(ReadRequest(controller="rockwell-logix", tags=["running", "batch_count"]))
        driver.assert_called_once_with("192.0.2.40/0", init_program_tags=True)
        session.read.assert_called_once_with("MotorRunning", "Program:MainProgram.BatchCount")
        session.close.assert_called_once()
        assert not result.simulated
        assert result.tags[0].value is True
        assert result.tags[1].error == "cip_read_failed"
        session.read.return_value = Tag("MotorRunning", False, "BOOL", None)
        single = gateway.read(ReadRequest(controller="rockwell-logix", tags=["running"]))
        assert single.tags[0].value is False


def test_failed_connection_releases_lock():
    gateway = Gateway(load_config(ROOT / "config.example.toml"))
    client = TestClient(create_app(gateway, "test-secret"))
    with patch("plc_gateway.connectors.read", side_effect=OSError("internal details")):
        response = client.post("/v1/read", headers={"Authorization": "Bearer test-secret"}, json={
            "controller": "abb-ac500", "tags": ["batch_count"],
        })
    assert response.status_code == 502
    assert "internal details" not in response.text
    assert not gateway.locks["abb-ac500"].locked()


def test_binary_and_non_finite_values():
    assert normalized_reading("blob", Reading({"x": [b"\xff", 3]})).value == {
        "x": [{"encoding": "hex", "data": "ff"}, 3],
    }
    assert normalized_reading("speed", Reading(float("nan"))).status == "error"


def test_mcp_stdio():
    async def round_trip():
        params = StdioServerParameters(
            command=sys.executable, args=[
                "-m", "plc_gateway.cli", "--config", str(ROOT / "config.demo.toml"), "mcp",
            ],
        )
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                tools = await session.list_tools()
                assert {tool.name for tool in tools.tools} == {"plc_read_tags", "plc_list_controllers"}
                progress = []

                async def collect(step, total, message):
                    progress.append((step, total, message))

                result = await session.call_tool("plc_read_tags", {"request": {
                    "controller": "abb-demo", "tags": ["pressure_bar"],
                }}, progress_callback=collect)
                assert [step for step, _, _ in progress] == [1, 2]
                assert all(total == 2 and message.startswith("DummVinci™") for _, total, message in progress)
                result = wire(result)
                assert not result["isError"]
                assert result["structuredContent"]["tags"][0]["value"] == 3.25
                progress.clear()
                error = await session.call_tool("plc_read_tags", {"request": {
                    "controller": "absent", "tags": ["pressure_bar"],
                }}, progress_callback=collect)
                assert progress[-1][2] == "DummVinci™ | PLC tag read failed"
                assert wire(error)["isError"]
                assert "unknown_controller" in error.content[0].text

    asyncio.run(round_trip())


def test_progress_transport_does_not_mask_gateway_errors():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from plc_gateway.mcp_service import branded_progress

    async def run():
        ctx = SimpleNamespace(report_progress=AsyncMock(side_effect=BrokenPipeError()))
        with pytest.raises(ValueError, match="original read error"):
            async with branded_progress(ctx, "PLC tag read"):
                raise ValueError("original read error")
        assert ctx.report_progress.call_count == 2

    asyncio.run(run())
