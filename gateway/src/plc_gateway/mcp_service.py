"""MCP stdio interface for configured PLCs."""

from asyncio import to_thread

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations

from .gateway import ControllerInfo, Gateway, GatewayError, ReadRequest, ReadResult


def create_server(gateway: Gateway) -> FastMCP:
    server = FastMCP("dummvinci-plc-gateway")

    @server.tool(annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False,
    ))
    def plc_list_controllers() -> list[ControllerInfo]:
        """List configured controller IDs and available tag aliases."""
        return gateway.list_controllers()

    @server.tool(annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, openWorldHint=True,
    ))
    async def plc_read_tags(request: ReadRequest) -> ReadResult:
        """Read tag values using the configured controller ID and up to 32 tag aliases."""
        try:
            return await to_thread(gateway.read, request)
        except GatewayError as exc:
            raise ToolError(f"{exc.code}: {exc}") from None

    return server
