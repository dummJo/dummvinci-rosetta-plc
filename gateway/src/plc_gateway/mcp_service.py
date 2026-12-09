"""MCP stdio interface for configured PLCs."""

from asyncio import to_thread
from contextlib import asynccontextmanager

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations

from .gateway import ControllerInfo, Gateway, GatewayError, ReadRequest, ReadResult


@asynccontextmanager
async def branded_progress(ctx: Context, action: str):
    await ctx.report_progress(1, 2, f"DummVinci™ | {action} started")
    try:
        yield
    except Exception:
        await ctx.report_progress(2, 2, f"DummVinci™ | {action} failed")
        raise
    else:
        await ctx.report_progress(2, 2, f"DummVinci™ | {action} complete")


def create_server(gateway: Gateway) -> FastMCP:
    server = FastMCP("dummvinci-plc-gateway")

    @server.tool(annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False,
    ))
    async def plc_list_controllers(ctx: Context) -> list[ControllerInfo]:
        """List configured controller IDs and available tag aliases."""
        async with branded_progress(ctx, "Controller inventory"):
            return gateway.list_controllers()

    @server.tool(annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, openWorldHint=True,
    ))
    async def plc_read_tags(request: ReadRequest, ctx: Context) -> ReadResult:
        """Read tag values using the configured controller ID and up to 32 tag aliases."""
        async with branded_progress(ctx, "PLC tag read"):
            try:
                return await to_thread(gateway.read, request)
            except GatewayError as exc:
                raise ToolError(f"{exc.code}: {exc}") from None

    return server
