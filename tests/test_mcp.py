"""Unit and integration tests for Dual-Transport MCP (stdio + authenticated SSE)."""

from __future__ import annotations

import io
import json
import logging
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from real_estate_deal_desk_mcp.config import Settings
from real_estate_deal_desk_mcp.mcp.protocol import MCPProtocolHandler
from real_estate_deal_desk_mcp.mcp.server_sse import create_app
from real_estate_deal_desk_mcp.mcp.server_stdio import (
    MCP_PROTOCOL_VERSION,
    handle_jsonrpc_request,
    run_stdio_loop,
)
from real_estate_deal_desk_mcp.observability import SensitiveQueryParamFilter, configure_logging


def _make_settings(
    tmp_path: Path,
    *,
    environment: str = "development",
    require_auth: bool = False,
    mcp_api_key: str = "",
    max_payload_size_bytes: int = 10_485_760,
) -> Settings:
    return Settings(
        environment=environment,  # type: ignore[arg-type]
        require_auth=require_auth,
        mcp_api_key=mcp_api_key,
        plan_signing_secret="test-signing-secret-0123456789abcdef",  # pragma: allowlist secret
        real_estate_deal_desk_mcp_webhook_secret=(
            "test-webhook-secret-0123456789abcdef"  # pragma: allowlist secret
        ),
        db_path=tmp_path / "ledger.db",
        audit_log_dir=tmp_path / "audit_logs",
        underwriting_thresholds_path=Path("config/underwriting_thresholds.json"),
        max_payload_size_bytes=max_payload_size_bytes,
    )


def _sample_deal_packet(deal_id: str = "DEAL-MCP-001") -> dict[str, Any]:
    return {
        "deal_id": deal_id,
        "property_address": "123 Café Résumé 🏠 Oak St",
        "purchase_price": 500_000.0,
        "noi": 40_000.0,
        "annual_pre_tax_cash_flow": 12_000.0,
        "total_cash_invested": 120_000.0,
        "monthly_piti": 2_200.0,
        "monthly_hoa": 150.0,
        "fema_flood_zone": "X",
        "deal_type": "investment",
        "seller_disclosure": {"roof_age_years": 5.0},
        "home_inspection": {"estimated_roof_age_years": 6.0},
        "hoa_bylaws": {"rental_ban": False},
        "property_comps": [
            {"comp_address": "125 Oak St", "sale_price": 510_000.0, "cap_rate": 0.08}
        ],
    }


def test_stdio_initialize_multibyte_utf8_and_oversized_frame(tmp_path: Path) -> None:
    handler = MCPProtocolHandler(settings=_make_settings(tmp_path))
    init_req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    notify_req = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
    utf8_req = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "ingest_deal_packet",
                "arguments": {"deal_packet": _sample_deal_packet()},
            },
        },
        ensure_ascii=False,
    )
    oversized_req = json.dumps({"jsonrpc": "2.0", "id": 3, "method": "ping", "pad": "x" * 2500})
    follow_up = json.dumps({"jsonrpc": "2.0", "id": 4, "method": "ping"})

    raw_input = "\n".join([init_req, notify_req, utf8_req, oversized_req, follow_up]) + "\n"
    in_buf = io.BytesIO(raw_input.encode("utf-8"))
    out_buf = io.BytesIO()

    run_stdio_loop(
        stdin_stream=in_buf,
        stdout_stream=out_buf,
        max_frame_bytes=2048,
        handler=handler,
    )

    lines = [json.loads(line) for line in out_buf.getvalue().decode("utf-8").splitlines() if line]
    assert len(lines) == 4
    assert lines[0]["result"]["protocolVersion"] == MCP_PROTOCOL_VERSION
    assert lines[0]["result"]["capabilities"] == {"tools": {}, "prompts": {}, "resources": {}}

    ingest_result = json.loads(lines[1]["result"]["content"][0]["text"])
    assert ingest_result["status"] == "ingested"
    assert ingest_result["chunks_ingested"] == 4

    assert lines[2]["error"]["code"] == -32600
    assert lines[3]["id"] == 4
    assert lines[3]["result"] == {}


def test_stdio_broken_pipe_and_eof_graceful(tmp_path: Path) -> None:
    handler = MCPProtocolHandler(settings=_make_settings(tmp_path))

    class _EofStream(io.BytesIO):
        def readline(self, size: int | None = -1) -> bytes:
            raise EOFError("closed")

    out_buf = io.BytesIO()
    run_stdio_loop(stdin_stream=_EofStream(), stdout_stream=out_buf, handler=handler)
    assert out_buf.getvalue() == b""

    class _BrokenPipeOut(io.BytesIO):
        def write(self, data: bytes) -> int:  # type: ignore[override]
            raise BrokenPipeError("pipe closed")

    in_buf = io.BytesIO(b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
    run_stdio_loop(stdin_stream=in_buf, stdout_stream=_BrokenPipeOut(), handler=handler)

    # Parse error & non-dict & unknown method
    bad_in = io.BytesIO(b"{bad json\n[1,2,3]\n")
    bad_out = io.BytesIO()
    run_stdio_loop(stdin_stream=bad_in, stdout_stream=bad_out, handler=handler)
    err_lines = [json.loads(line) for line in bad_out.getvalue().decode("utf-8").splitlines()]
    assert err_lines[0]["error"]["code"] == -32700
    assert err_lines[1]["error"]["code"] == -32600

    unknown = handle_jsonrpc_request({"jsonrpc": "2.0", "id": 9, "method": "nope"}, handler=handler)
    assert unknown is not None
    assert unknown["error"]["code"] == -32601


def test_sse_auth_fail_closed_and_all_auth_transports(tmp_path: Path) -> None:
    prod_settings = _make_settings(tmp_path, environment="production", mcp_api_key="")
    prod_app = create_app(prod_settings)
    with TestClient(prod_app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/v1/health").status_code == 200
        assert client.get("/v1/sse").status_code == 401
        assert client.post("/v1/messages", json={"jsonrpc": "2.0", "id": 1}).status_code == 401

    secret_key = "super-secret-mcp-key-xyz"
    auth_settings = _make_settings(tmp_path, require_auth=True, mcp_api_key=secret_key)
    auth_app = create_app(auth_settings)
    with TestClient(auth_app) as client:
        assert client.post("/messages", json={"jsonrpc": "2.0", "id": 1}).status_code == 401
        assert (
            client.post(
                "/v1/messages",
                headers={"Authorization": "Bearer wrong-key"},
                json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            ).status_code
            == 401
        )

        # Bearer
        r_bearer = client.post(
            "/v1/messages",
            headers={"Authorization": f"Bearer {secret_key}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        )
        assert r_bearer.status_code == 200

        # X-API-Key
        r_header = client.post(
            "/messages",
            headers={"X-API-Key": secret_key},
            json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
        )
        assert r_header.status_code == 200

        # Query param ?apiKey= on SSE stream
        with client.stream("GET", f"/v1/sse?apiKey={secret_key}") as sse_resp:
            assert sse_resp.status_code == 200
            chunks: list[str] = []
            for line in sse_resp.iter_lines():
                if line:
                    chunks.append(line)
                if len(chunks) >= 4:
                    break
            joined = "\n".join(chunks)
            assert "event: endpoint" in joined
            assert "/v1/messages" in joined
            assert MCP_PROTOCOL_VERSION in joined


def test_uvicorn_access_query_param_redaction() -> None:
    configure_logging()
    uvicorn_access = logging.getLogger("uvicorn.access")
    assert any(isinstance(f, SensitiveQueryParamFilter) for f in uvicorn_access.filters)

    filt = SensitiveQueryParamFilter()
    record = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s" %d',
        args=("127.0.0.1", "GET", "/v1/sse?apiKey=secret-token-999&foo=bar", 200),
        exc_info=None,
    )
    assert filt.filter(record) is True
    formatted = record.getMessage()
    assert "secret-token-999" not in formatted
    assert "apiKey=***" in formatted


@pytest.mark.asyncio
async def test_sse_dual_layer_10mb_body_guard_header_and_streaming(tmp_path: Path) -> None:
    small_cap_settings = _make_settings(tmp_path, max_payload_size_bytes=1024)
    app = create_app(small_cap_settings)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Layer 1: Fast-path Content-Length > max_bytes -> HTTP 413
        resp_header = await client.post(
            "/v1/messages",
            content=b"a" * 2048,
            headers={"Content-Type": "application/json", "Content-Length": "2048"},
        )
        assert resp_header.status_code == 413

        # Invalid Content-Length -> HTTP 400
        resp_bad_cl = await client.post(
            "/v1/messages",
            content=b"{}",
            headers={"Content-Type": "application/json", "Content-Length": "not-an-int"},
        )
        assert resp_bad_cl.status_code == 400

        # Layer 2: Streaming chunked body without Content-Length -> HTTP 413 before heap buffering
        async def oversized_chunks() -> Any:
            for _ in range(4):
                yield b"b" * 512

        resp_stream = await client.post(
            "/v1/messages",
            content=oversized_chunks(),
            headers={"Content-Type": "application/json"},
        )
        assert resp_stream.status_code == 413


def test_mcp_tools_prompts_resources_and_shutdown_checkpoint(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings)

    with patch.object(
        app.state.protocol_handler.ledger,
        "checkpoint",
        wraps=app.state.protocol_handler.ledger.checkpoint,
    ) as mock_checkpoint:
        with TestClient(app) as client:
            # 1. tools/list
            tools_resp = client.post(
                "/v1/messages",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            ).json()
            tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
            assert tool_names == {
                "ingest_deal_packet",
                "audit_property_deal",
                "generate_deal_brief",
                "get_deal_audit_summary",
            }

            # 2. ingest_deal_packet
            ingest_resp = client.post(
                "/v1/messages",
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "ingest_deal_packet",
                        "arguments": {"deal_packet": _sample_deal_packet("DEAL-E2E-1")},
                    },
                },
            ).json()
            assert ingest_resp["result"]["isError"] is False

            # 3. audit_property_deal (dry_run=True then False)
            dry_resp = client.post(
                "/v1/messages",
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "audit_property_deal",
                        "arguments": {"deal_id": "DEAL-E2E-1", "dry_run": True},
                    },
                },
            ).json()
            dry_plan = json.loads(dry_resp["result"]["content"][0]["text"])
            assert dry_plan["execution_payload"]["dry_run"] is True

            # 4. generate_deal_brief (idempotent)
            brief_1 = client.post(
                "/v1/messages",
                json={
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "generate_deal_brief",
                        "arguments": {
                            "deal_id": "DEAL-E2E-1",
                            "idempotency_key": "idem-key-001",
                            "dry_run": False,
                        },
                    },
                },
            ).json()
            brief_2 = client.post(
                "/v1/messages",
                json={
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "generate_deal_brief",
                        "arguments": {
                            "deal_id": "DEAL-E2E-1",
                            "idempotency_key": "idem-key-001",
                            "dry_run": False,
                        },
                    },
                },
            ).json()
            plan_1 = json.loads(brief_1["result"]["content"][0]["text"])
            plan_2 = json.loads(brief_2["result"]["content"][0]["text"])
            assert plan_1["plan_signature"] == plan_2["plan_signature"]

            # 5. get_deal_audit_summary
            summary_resp = client.post(
                "/v1/messages",
                json={
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {"name": "get_deal_audit_summary", "arguments": {}},
                },
            ).json()
            summary = json.loads(summary_resp["result"]["content"][0]["text"])
            assert summary["total_events"] == 1
            assert summary["approved_count"] == 1

            # 6. Unknown deal_id -> isError=True; unknown tool -> -32602
            missing_deal = client.post(
                "/v1/messages",
                json={
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {
                        "name": "audit_property_deal",
                        "arguments": {"deal_id": "UNKNOWN-DEAL"},
                    },
                },
            ).json()
            assert missing_deal["result"]["isError"] is True

            unknown_tool = client.post(
                "/v1/messages",
                json={
                    "jsonrpc": "2.0",
                    "id": 8,
                    "method": "tools/call",
                    "params": {"name": "unknown_tool", "arguments": {}},
                },
            ).json()
            assert unknown_tool["error"]["code"] == -32602

            # 7. prompts/list & prompts/get
            prompts_list = client.post(
                "/v1/messages",
                json={"jsonrpc": "2.0", "id": 9, "method": "prompts/list"},
            ).json()
            prompt_names = {p["name"] for p in prompts_list["result"]["prompts"]}
            assert prompt_names == {"deal_audit_runbook", "broker_escalation_procedure"}

            for p_name in prompt_names:
                p_get = client.post(
                    "/v1/messages",
                    json={
                        "jsonrpc": "2.0",
                        "id": 10,
                        "method": "prompts/get",
                        "params": {"name": p_name, "arguments": {"deal_id": "DEAL-E2E-1"}},
                    },
                ).json()
                assert p_get["result"]["messages"][0]["role"] == "user"

            # 8. resources/list & resources/read
            res_list = client.post(
                "/v1/messages",
                json={"jsonrpc": "2.0", "id": 11, "method": "resources/list"},
            ).json()
            uris = {r["uri"] for r in res_list["result"]["resources"]}
            assert uris == {
                "dealdesk://audit/ledger",
                "dealdesk://policies/risk-matrix",
                "dealdesk://config/underwriting-thresholds",
                "dealdesk://runbooks/deal-audit",
            }
            for uri in uris:
                res_read = client.post(
                    "/v1/messages",
                    json={
                        "jsonrpc": "2.0",
                        "id": 12,
                        "method": "resources/read",
                        "params": {"uri": uri},
                    },
                ).json()
                assert res_read["result"]["contents"][0]["uri"] == uri

            # Unknown prompt/resource -> -32602
            assert (
                client.post(
                    "/v1/messages",
                    json={
                        "jsonrpc": "2.0",
                        "id": 13,
                        "method": "prompts/get",
                        "params": {"name": "nope"},
                    },
                ).json()["error"]["code"]
                == -32602
            )
            assert (
                client.post(
                    "/v1/messages",
                    json={
                        "jsonrpc": "2.0",
                        "id": 14,
                        "method": "resources/read",
                        "params": {"uri": "dealdesk://nope"},
                    },
                ).json()["error"]["code"]
                == -32602
            )

        mock_checkpoint.assert_called_with("TRUNCATE")
