"""Dual-transport MCP server package (stdio JSON-RPC 2.0 and FastAPI SSE)."""

from real_estate_deal_desk_mcp.mcp.protocol import MCPProtocolHandler
from real_estate_deal_desk_mcp.mcp.server_sse import create_app, verify_api_key
from real_estate_deal_desk_mcp.mcp.server_stdio import (
    MAX_STDIO_FRAME_BYTES,
    MCP_PROTOCOL_VERSION,
    handle_jsonrpc_request,
    run_stdio_loop,
)

__all__ = [
    "MAX_STDIO_FRAME_BYTES",
    "MCP_PROTOCOL_VERSION",
    "MCPProtocolHandler",
    "create_app",
    "handle_jsonrpc_request",
    "run_stdio_loop",
    "verify_api_key",
]
