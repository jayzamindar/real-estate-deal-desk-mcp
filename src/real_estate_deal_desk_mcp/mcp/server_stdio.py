"""Standard I/O JSON-RPC 2.0 MCP server with raw-byte newline buffering and 10MB cap."""

from __future__ import annotations

import json
import sys
from typing import Any, BinaryIO

from real_estate_deal_desk_mcp.observability import configure_logging

MCP_PROTOCOL_VERSION = "2024-11-05"
MAX_STDIO_FRAME_BYTES = 10_485_760  # 10MB


def _jsonrpc_error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def handle_jsonrpc_request(payload: dict[str, Any]) -> dict[str, Any]:
    """Dispatch a parsed JSON-RPC 2.0 request."""
    request_id = payload.get("id")
    method = payload.get("method")

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "serverInfo": {
                    "name": "real-estate-deal-desk-mcp",
                    "version": "0.1.0",
                },
                "capabilities": {
                    "tools": {},
                    "prompts": {},
                    "resources": {},
                },
            },
        }

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "tools": [
                    {"name": "ingest_deal_packet", "description": "Ingest deal into Hybrid RAG."},
                    {"name": "audit_property_deal", "description": "Audit property deal."},
                    {"name": "generate_deal_brief", "description": "Generate signed deal brief."},
                    {"name": "get_deal_audit_summary", "description": "Get audit ledger summary."},
                ]
            },
        }

    if method == "prompts/list":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "prompts": [
                    {"name": "deal_audit_runbook"},
                    {"name": "broker_escalation_procedure"},
                ]
            },
        }

    if method == "resources/list":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "resources": [
                    {"uri": "dealdesk://audit/ledger"},
                    {"uri": "dealdesk://policies/risk-matrix"},
                    {"uri": "dealdesk://config/underwriting-thresholds"},
                    {"uri": "dealdesk://runbooks/deal-audit"},
                ]
            },
        }

    return _jsonrpc_error(request_id, -32601, f"Method not found: {method}")


def run_stdio_loop(
    stdin_stream: BinaryIO | None = None,
    stdout_stream: BinaryIO | None = None,
    max_frame_bytes: int = MAX_STDIO_FRAME_BYTES,
) -> None:
    """Run line-delimited JSON-RPC 2.0 over raw byte streams with UTF-8 decoding."""
    configure_logging(sys.stderr)
    in_buf = stdin_stream or sys.stdin.buffer
    out_buf = stdout_stream or sys.stdout.buffer

    while True:
        try:
            raw_line = in_buf.readline(max_frame_bytes + 1)
        except (EOFError, BrokenPipeError):
            break

        if not raw_line:
            break

        if len(raw_line) > max_frame_bytes:
            err_resp = _jsonrpc_error(None, -32600, "Payload exceeds 10MB limit.")
            _write_frame(out_buf, err_resp)
            continue

        stripped = raw_line.strip()
        if not stripped:
            continue

        try:
            decoded = stripped.decode("utf-8")
            payload = json.loads(decoded)
            if not isinstance(payload, dict):
                response = _jsonrpc_error(None, -32600, "Invalid JSON-RPC request object.")
            else:
                response = handle_jsonrpc_request(payload)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            response = _jsonrpc_error(None, -32700, f"Parse error: {exc}")

        if not _write_frame(out_buf, response):
            break


def _write_frame(out_buf: BinaryIO, payload: dict[str, Any]) -> bool:
    try:
        encoded = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        out_buf.write(encoded)
        out_buf.flush()
        return True
    except BrokenPipeError:
        return False
