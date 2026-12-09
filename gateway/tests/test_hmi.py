import pytest
from fastapi.testclient import TestClient

from plc_gateway.config import GatewayConfig
from plc_gateway.gateway import Gateway
from plc_gateway.hmi import HmiManifest
from plc_gateway.rest import create_app


def dashboard_gateway() -> Gateway:
    return Gateway(GatewayConfig.model_validate({
        "controllers": {"test-plc": {"brand": "abb", "protocol": "demo", "tags": {"state": True}}},
    }))


def dashboard_manifest(alias="state") -> HmiManifest:
    return HmiManifest.model_validate({
        "schema_version": 1,
        "controller": "test-plc",
        "title": "Test Display",
        "widgets": [{"alias": alias, "title": "State", "alarm_when": "true"}],
    })


def test_hmi_pages_and_authenticated_read():
    client = TestClient(create_app(dashboard_gateway(), "secret", dashboard_manifest()))
    page = client.get("/hmi")
    assert page.status_code == 200
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert "secret" not in page.text
    assert client.get("/hmi/screen.js").status_code == 200
    assert client.get("/hmi/screen.css").status_code == 200
    assert client.get("/hmi/manifest").status_code == 401

    headers = {"Authorization": "Bearer secret"}
    config = client.get("/hmi/manifest", headers=headers).json()
    assert config.get("generated_by") is None
    tags = [widget["alias"] for widget in config["widgets"]]
    response = client.post("/v1/read", headers=headers, json={
        "controller": config["controller"], "tags": tags,
    })
    assert response.status_code == 200
    assert response.json()["tags"][0]["value"] is True


def test_hmi_must_match_configured_gateway_aliases():
    with pytest.raises(ValueError, match="Unknown HMI aliases: absent"):
        create_app(dashboard_gateway(), hmi=dashboard_manifest("absent"))


def test_gateway_works_without_hmi():
    client = TestClient(create_app(dashboard_gateway()))
    assert client.get("/health").status_code == 200
    assert client.get("/hmi").status_code == 404


def test_hmi_preserves_generator_attribution():
    manifest = dashboard_manifest().model_copy(update={"generated_by": "DummVinci™ Rosetta PLC"})
    client = TestClient(create_app(dashboard_gateway(), hmi=manifest))
    assert client.get("/hmi/manifest").json()["generated_by"] == "DummVinci™ Rosetta PLC"
