"""Serve an optional read-only HMI over the same origin as the gateway API."""

from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse, JSONResponse
from pydantic import Field

from .config import Alias, Name, Settings
from .gateway import Gateway

ASSETS = Path(__file__).with_name("hmi_assets")


class Widget(Settings):
    alias: Alias
    title: Name
    unit: Name | None = None
    alarm_when: Literal["true", "false"] | None = None


class HmiManifest(Settings):
    schema_version: Literal[1]
    controller: Alias
    title: Name
    generated_by: Name | None = None
    widgets: list[Widget] = Field(min_length=1, max_length=32)

    def validate_controller(self, gateway: Gateway) -> None:
        target = gateway.config.controllers.get(self.controller)
        aliases = [widget.alias for widget in self.widgets]
        if target is None:
            raise ValueError(f"Unknown HMI controller: {self.controller}")
        if len(set(aliases)) != len(aliases):
            raise ValueError("HMI aliases must be unique.")
        unknown = sorted(set(aliases) - target.tags.keys())
        if unknown:
            raise ValueError(f"Unknown HMI aliases: {', '.join(unknown)}")


def mount_hmi(app: FastAPI, manifest: HmiManifest, authorize, gateway: Gateway) -> None:
    manifest.validate_controller(gateway)

    @app.get("/hmi", include_in_schema=False)
    def dashboard():
        return FileResponse(ASSETS / "index.html", headers={
            "Content-Security-Policy": "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
            "X-Content-Type-Options": "nosniff",
        })

    @app.get("/hmi/screen.js", include_in_schema=False)
    def script():
        return FileResponse(ASSETS / "screen.js", media_type="application/javascript")

    @app.get("/hmi/screen.css", include_in_schema=False)
    def stylesheet():
        return FileResponse(ASSETS / "screen.css", media_type="text/css")

    @app.get("/hmi/manifest", dependencies=[Depends(authorize)], response_model=HmiManifest)
    def configuration() -> JSONResponse:
        excluded = {"generated_by"} if manifest.generated_by is None else None
        return JSONResponse(manifest.model_dump(mode="json", exclude=excluded))
