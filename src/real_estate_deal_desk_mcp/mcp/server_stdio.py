"""Standard I/O JSON-RPC 2.0 MCP server with raw-byte newline buffering and 10MB cap."""

from __future__ import annotations

import json
import sys
from typing import Any, BinaryIO

from real_estate_deal_desk_mcp.mcp.protocol import (
    MCP_PROTOCOL_VERSION,
    MCPProtocolHandler,
    jsonrpc_error,
)
from real_estate_deal_desk_mcp.observability import configure_logging

MAX_STDIO_FRAME_BYTES = 10_485_760  # 10MB


def handle_jsonrpc_request(
    payload: dict[str, Any],
    handler: MCPProtocolHandler | None = None,
) -> dict[str, Any] | None:
    """Dispatch a parsed JSON-RPC 2.0 request."""
    active_handler = handler or MCPProtocolHandler()
    return active_handler.handle_request(payload)


def _drain_oversized_line(in_buf: BinaryIO, initial_chunk: bytes) -> None:
    """Consume remaining bytes of an oversized frame until newline or EOF."""
    if initial_chunk.endswith(b"\n"):
        return
    while True:
        try:
            tail = in_buf.readline(65_536)
        except (EOFError, BrokenPipeError):
            return
        if not tail or tail.endswith(b"\n"):
            return


def run_stdio_loop(
    stdin_stream: BinaryIO | None = None,
    stdout_stream: BinaryIO | None = None,
    max_frame_bytes: int = MAX_STDIO_FRAME_BYTES,
    handler: MCPProtocolHandler | None = None,
) -> None:
    """Run line-delimited JSON-RPC 2.0 over raw byte streams with UTF-8 decoding."""
    configure_logging(sys.stderr)
    in_buf = stdin_stream or sys.stdin.buffer
    out_buf = stdout_stream or sys.stdout.buffer
    active_handler = handler or MCPProtocolHandler()

    while True:
        try:
            raw_line = in_buf.readline(max_frame_bytes + 1)
        except (EOFError, BrokenPipeError):
            break

        if not raw_line:
            break

        if len(raw_line) > max_frame_bytes:
            _drain_oversized_line(in_buf, raw_line)
            err_resp = jsonrpc_error(None, -32600, "Payload exceeds 10MB limit.")
            if not _write_frame(out_buf, err_resp):
                break
            continue

        stripped = raw_line.strip()
        if not stripped:
            continue

        try:
            decoded = stripped.decode("utf-8")
            payload = json.loads(decoded)
            if not isinstance(payload, dict):
                response: dict[str, Any] | None = jsonrpc_error(
                    None, -32600, "Invalid JSON-RPC request object."
                )
            else:
                response = active_handler.handle_request(payload)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            response = jsonrpc_error(None, -32700, f"Parse error: {exc}")

        if response is not None and not _write_frame(out_buf, response):
            break


def _write_frame(out_buf: BinaryIO, payload: dict[str, Any]) -> bool:
    try:
        encoded = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        out_buf.write(encoded)
        out_buf.flush()
        return True
    except BrokenPipeError:
        return False


__all__ = [
    "MAX_STDIO_FRAME_BYTES",
    "MCP_PROTOCOL_VERSION",
    "handle_jsonrpc_request",
    "run_stdio_loop",
]
