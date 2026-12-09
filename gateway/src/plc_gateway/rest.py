"""HTTP interface for the standalone gateway."""

from secrets import compare_digest

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .gateway import ControllerInfo, Gateway, GatewayError, ReadRequest, ReadResult
from .hmi import HmiManifest, mount_hmi


def create_app(
    gateway: Gateway, token: str | None = None, hmi: HmiManifest | None = None,
) -> FastAPI:
    if not token and not gateway.config.demo_only:
        raise ValueError("Set PLC_GATEWAY_API_TOKEN to serve real PLC targets over HTTP.")
    app = FastAPI(title="DummVinci PLC Gateway", version="0.2.0")
    bearer = HTTPBearer(auto_error=False)

    def authorize(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if token and (
            not credentials or not compare_digest(credentials.credentials.encode(), token.encode())
        ):
            raise HTTPException(status_code=401, detail="Bearer token required.",
                                headers={"WWW-Authenticate": "Bearer"})

    @app.exception_handler(GatewayError)
    async def gateway_error(_request: Request, exc: GatewayError):
        return JSONResponse(
            status_code=exc.status, content={"error": exc.code, "message": str(exc)}
        )

    @app.get("/", include_in_schema=False)
    def documentation():
        return RedirectResponse(url=app.docs_url)

    @app.get("/health")
    def health():
        """Check the API process status."""
        return {"status": "ok", "simulated_only": gateway.config.demo_only}

    @app.get("/v1/controllers", dependencies=[Depends(authorize)])
    def controllers() -> list[ControllerInfo]:
        """List configured controller IDs and their readable tag aliases."""
        return gateway.list_controllers()

    @app.post("/v1/read", dependencies=[Depends(authorize)])
    def read(request: ReadRequest) -> ReadResult:
        """Read 1–32 distinct tag aliases from one controller."""
        return gateway.read(request)

    if hmi is not None:
        mount_hmi(app, hmi, authorize, gateway)

    return app
