"""MCP stdio interface for configured PLCs."""

import logging
from asyncio import to_thread
from contextlib import asynccontextmanager

from mcp.types import ToolAnnotations

try:  # MCP SDK 2.x renamed FastMCP to MCPServer.
    from mcp.server.mcpserver import Context, MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
except ModuleNotFoundError as exc:
    if exc.name != "mcp.server.mcpserver":
        raise
    from mcp.server.fastmcp import Context, FastMCP as MCPServer
    from mcp.server.fastmcp.exceptions import ToolError

from .gateway import ControllerInfo, Gateway, GatewayError, ReadRequest, ReadResult


@asynccontextmanager
async def branded_progress(ctx: Context, action: str):
    async def report(step: int, status: str) -> None:
        try:
            await ctx.report_progress(step, 2, f"DummVinci™ | {action} {status}")
        except Exception:
            logging.getLogger(__name__).debug("Unable to send MCP progress", exc_info=True)

    await report(1, "started")
    try:
        yield
    except Exception:
        await report(2, "failed")
        raise
    else:
        await report(2, "complete")


def create_server(gateway: Gateway) -> MCPServer:
    server = MCPServer("dummvinci-plc-gateway")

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
