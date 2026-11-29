"""Phase 9 Enterprise Security Hardening & Zero-Hallucination Guardrails regression tests."""

from __future__ import annotations

import hmac
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from real_estate_deal_desk_mcp.config import CatalogNotFoundError, Settings
from real_estate_deal_desk_mcp.guardrails import (
    GuardrailEngine,
    build_broker_escalation_notice,
    build_crm_sync_payload,
    canonicalize_plan,
    sign_plan,
    validate_signing_secret,
    verify_plan_signature,
)
from real_estate_deal_desk_mcp.heuristics.engine import DeterministicHeuristicsEngine
from real_estate_deal_desk_mcp.heuristics.underwriting import (
    load_thresholds_with_fallback,
    load_underwriting_thresholds,
)
from real_estate_deal_desk_mcp.mcp.protocol import MCPProtocolHandler
from real_estate_deal_desk_mcp.mcp.server_sse import MaxBodySizeMiddleware, create_app
from real_estate_deal_desk_mcp.models.deal_packet import (
    DealPacket,
    HOABylaws,
    HomeInspection,
    PropertyComp,
    SellerDisclosure,
)
from real_estate_deal_desk_mcp.models.enums import normalize_identifier
from real_estate_deal_desk_mcp.models.remediation import (
    DealAction,
    DealBriefPlan,
    UnderwritingMetrics,
)
from real_estate_deal_desk_mcp.observability import SensitiveQueryParamFilter, configure_logging
from real_estate_deal_desk_mcp.reasoner.client import GeminiReasonerClient
from real_estate_deal_desk_mcp.reasoner.openrouter import (
    OpenRouterFallbackClient,
    strip_think_blocks,
)
from real_estate_deal_desk_mcp.reasoner.prompt_compiler import (
    ALLOWED_GEMINI_FIELDS,
    clean_gemini_schema,
)


def _sample_packet(
    *,
    deal_id: str = "deal-p9-001",
    deal_type: str = "investment",
    purchase_price: float = 400_000.0,
    noi: float = 28_000.0,
    annual_pre_tax_cash_flow: float = 9_000.0,
    total_cash_invested: float = 100_000.0,
    fema_flood_zone: str = "X",
    water_omitted: bool = False,
    roof_delta: float = 0.0,
    hoa_rental_ban: bool = False,
) -> DealPacket:
    return DealPacket(
        deal_id=deal_id,
        property_address="900 Security Blvd, Austin, TX 78701",
        deal_type=deal_type,  # type: ignore[arg-type]
        purchase_price=purchase_price,
        noi=noi,
        annual_pre_tax_cash_flow=annual_pre_tax_cash_flow,
        total_cash_invested=total_cash_invested,
        monthly_piti=2100.0,
        monthly_hoa=150.0,
        fema_flood_zone=fema_flood_zone,
        seller_disclosure=SellerDisclosure(
            water_intrusion_reported=False,
            foundation_defects_reported=False,
            roof_age_years=5.0,
            unpermitted_work_reported=False,
        ),
        home_inspection=HomeInspection(
            water_intrusion_found=water_omitted,
            foundation_defects_found=False,
            estimated_roof_age_years=5.0 + roof_delta,
            unpermitted_work_found=False,
        ),
        hoa_bylaws=HOABylaws(rental_ban=hoa_rental_ban, short_term_rental_ban=False),
        property_comps=[PropertyComp(comp_address="902 Security Blvd", sale_price=410_000.0)],
    )


def _sample_plan(
    *,
    deal_id: str = "deal-p9-001",
    plan_id: str = "plan-p9-001",
    ttl_seconds: int = 300,
    actions: list[DealAction] | None = None,
    execution_payload: dict[str, Any] | None = None,
) -> DealBriefPlan:
    now = datetime.now(UTC)
    return DealBriefPlan(
        plan_id=plan_id,
        deal_id=deal_id,
        issued_at=now,
        expires_at=now + timedelta(seconds=ttl_seconds),
        engine_tier="deterministic",
        underwriting_metrics=UnderwritingMetrics(
            cap_rate=0.07,
            cash_on_cash_return=0.09,
            monthly_carrying_cost=2250.0,
            passes_cap_rate=True,
            passes_cash_on_cash=True,
        ),
        actions=actions
        or [
            DealAction(
                action_type="APPROVE_DEAL_BRIEF",
                risk_score=1,
                rationale="Deal satisfies all underwriting and compliance checks.",
                mitigations=["Standard closing checklist"],
                rollback_steps=["Revert CRM stage to PENDING"],
            )
        ],
        execution_payload=execution_payload or {},
    )


# ---------------------------------------------------------------------------
# 9.1, 9.10, 9.21: Authenticated SSE, 10MB Streaming Guard, Async Offload, Log Redaction
# ---------------------------------------------------------------------------


def test_sse_auth_header_and_query_param_and_fail_closed(tmp_path: Path) -> None:
    """Verify Bearer, X-API-Key, ?apiKey=, and fail-closed 401 in production."""
    prod_unset = Settings(
        environment="production",
        require_auth=True,
        mcp_api_key="",
        plan_signing_secret="prod-secret-xyz-123",
        real_estate_deal_desk_mcp_webhook_secret="prod-webhook-xyz-123",
        db_path=tmp_path / "prod_unset.db",
        audit_log_dir=tmp_path / "logs_unset",
    )
    app_unset = create_app(prod_unset)
    with TestClient(app_unset) as client:
        resp = client.post("/v1/messages", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        assert resp.status_code == 401

    with pytest.raises(RuntimeError, match="MCP_API_KEY"):
        prod_unset.validate_auth_config()

    authed = Settings(
        environment="production",
        require_auth=True,
        mcp_api_key="super-secret-api-key-999",  # pragma: allowlist secret
        plan_signing_secret="prod-secret-xyz-123",
        real_estate_deal_desk_mcp_webhook_secret="prod-webhook-xyz-123",
        db_path=tmp_path / "authed.db",
        audit_log_dir=tmp_path / "logs_authed",
    )
    app_authed = create_app(authed)
    with TestClient(app_authed) as client:
        assert (
            client.post(
                "/v1/messages",
                headers={"Authorization": "Bearer wrong-key"},
                json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/v1/messages",
                headers={"Authorization": "Bearer super-secret-api-key-999"},
                json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/v1/messages",
                headers={"X-API-Key": "super-secret-api-key-999"},
                json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/v1/messages?apiKey=super-secret-api-key-999",
                json={"jsonrpc": "2.0", "id": 3, "method": "ping"},
            ).status_code
            == 200
        )


def test_dual_layer_10mb_payload_limit_header_and_streaming(tmp_path: Path) -> None:
    """Verify fast-path Content-Length and streaming chunk counter both return HTTP 413."""
    settings = Settings(
        db_path=tmp_path / "size.db",
        audit_log_dir=tmp_path / "logs_size",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        resp = client.post(
            "/v1/messages",
            headers={"Content-Length": str(10_485_760 + 1)},
            content=b"{}",
        )
        assert resp.status_code == 413

    async def _run_streaming_over_limit() -> int:
        sent_messages: list[dict[str, Any]] = []

        async def dummy_app(scope: Any, receive: Any, send: Any) -> None:
            while True:
                msg = await receive()
                if not msg.get("more_body", False):
                    break

        middleware = MaxBodySizeMiddleware(dummy_app, max_bytes=1024)
        chunks = [
            {"type": "http.request", "body": b"a" * 600, "more_body": True},
            {"type": "http.request", "body": b"b" * 600, "more_body": False},
        ]

        async def receive() -> dict[str, Any]:
            return chunks.pop(0)

        async def send(message: dict[str, Any]) -> None:
            sent_messages.append(message)

        await middleware({"type": "http", "headers": []}, receive, send)
        return int(sent_messages[0]["status"])

    import asyncio

    status_code = asyncio.run(_run_streaming_over_limit())
    assert status_code == 413


def test_mcp_tools_call_offloads_via_asyncio_to_thread(tmp_path: Path) -> None:
    """Verify handle_request_async offloads tools/call DB writes to asyncio.to_thread."""
    import asyncio

    settings = Settings(db_path=tmp_path / "offload.db", audit_log_dir=tmp_path / "logs")
    handler = MCPProtocolHandler(settings=settings)
    try:
        called_with: list[Any] = []

        async def spy_to_thread(func: Any, *args: Any, **kwargs: Any) -> Any:
            called_with.append(func)
            return func(*args, **kwargs)

        with patch(
            "real_estate_deal_desk_mcp.mcp.protocol.asyncio.to_thread", side_effect=spy_to_thread
        ):
            result = asyncio.run(
                handler.handle_request_async(
                    {
                        "jsonrpc": "2.0",
                        "id": 99,
                        "method": "tools/call",
                        "params": {"name": "get_deal_audit_summary", "arguments": {}},
                    }
                )
            )
        assert result is not None
        assert len(called_with) == 1
    finally:
        handler.telemetry.shutdown()


def test_sensitive_query_param_filter_redacts_uvicorn_access_logs() -> None:
    """Verify SensitiveQueryParamFilter scrubs ?apiKey=... in msg and args."""
    configure_logging()
    uvicorn_access = logging.getLogger("uvicorn.access")
    assert any(isinstance(f, SensitiveQueryParamFilter) for f in uvicorn_access.filters)

    flt = SensitiveQueryParamFilter()
    record = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s" %s',
        args=("127.0.0.1", "GET", "/v1/sse?apiKey=secret-token-123&foo=bar", "200"),
        exc_info=None,
    )
    assert flt.filter(record) is True
    formatted = record.getMessage()
    assert "secret-token-123" not in formatted
    assert "apiKey=***" in formatted


# ---------------------------------------------------------------------------
# 9.2, 9.13, 9.18: Canonical HMAC-SHA256, Anti-Replay TTL, Nonce, NFKC, Fail-Closed
# ---------------------------------------------------------------------------


def test_full_payload_canonical_hmac_and_anti_replay() -> None:
    """Verify canonical JSON, execution_payload sealing, 300s TTL, and nonce replay checks."""
    secret = "phase9-hmac-secret-key"
    plan = _sample_plan(
        execution_payload={"crm_sync_payload": {"target_stage": "APPROVED_FOR_CLOSING"}}
    )
    canonical = canonicalize_plan(plan)
    assert canonical == json.dumps(
        plan.model_dump(mode="json", exclude={"plan_digest", "plan_signature"}),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )

    signed = sign_plan(plan, secret=secret, environment="production")
    assert verify_plan_signature(signed, secret=secret) is True

    # Tampering with execution_payload must invalidate HMAC signature
    tampered_payload = signed.model_copy(
        update={"execution_payload": {"crm_sync_payload": {"target_stage": "HACKED"}}}
    )
    assert verify_plan_signature(tampered_payload, secret=secret) is False

    # Anti-replay TTL: current_time >= expires_at must fail
    assert verify_plan_signature(signed, secret=secret, now=signed.expires_at) is False

    # Anti-replay nonce: seen plan_id must fail
    assert verify_plan_signature(signed, secret=secret, seen_plan_ids={signed.plan_id}) is False

    # TTL > 300s must be rejected by DealBriefPlan validator
    with pytest.raises(ValueError, match="300"):
        _sample_plan(ttl_seconds=301)

    # Fail-closed production secret enforcement
    for bad_secret in ("", "   ", "default", "replace-with-random-secret"):
        with pytest.raises(RuntimeError, match="PLAN_SIGNING_SECRET"):
            validate_signing_secret(bad_secret, environment="production")


def test_unicode_nfkc_normalization_and_idempotency_dedup() -> None:
    """Verify NFKC homoglyph/NBSP normalization and idempotency_key deduplication."""
    assert normalize_identifier("  \uff24\uff25\uff21\uff2c-\u00a0001 ") == "deal- 001"
    assert normalize_identifier("DEAL\u00a0-1") == "deal -1"

    engine = GuardrailEngine(signing_secret="phase9-secret", environment="production")
    plan_a = _sample_plan(deal_id="\uff24\uff25\uff21\uff2c-009", plan_id="PLAN-009")
    signed_a = engine.apply(plan_a, idempotency_key="IDEM-KEY-009")
    assert signed_a.deal_id == "deal-009"
    assert signed_a.plan_id == "plan-009"

    # Replaying same idempotency_key (even with fullwidth casing) returns cached plan
    plan_b = _sample_plan(deal_id="deal-009", plan_id="plan-009-new")
    signed_b = engine.apply(plan_b, idempotency_key="\uff49\uff44\uff45\uff4d-key-009")
    assert hmac.compare_digest(signed_a.plan_signature, signed_b.plan_signature)
    assert signed_b.plan_id == signed_a.plan_id


# ---------------------------------------------------------------------------
# 9.3, 9.4, 9.9: Underwriting Math, Contradictions, FEMA, CatalogNotFoundError
# ---------------------------------------------------------------------------


def test_underwriting_contradictions_fema_and_catalog_fallback(tmp_path: Path) -> None:
    """Verify Cap Rate/CoC floor, contradictions, FEMA AE/VE, and CatalogNotFoundError."""
    engine = DeterministicHeuristicsEngine()

    # Cap rate = 16000/400000 = 4.0% (< 5.5%), CoC = 5000/100000 = 5.0% (< 7.0%)
    # Plus water intrusion omission, roof delta 5 yrs, HOA rental ban, FEMA VE
    risky_packet = _sample_packet(
        noi=16_000.0,
        annual_pre_tax_cash_flow=5_000.0,
        fema_flood_zone=" \uff56\uff45 ",
        water_omitted=True,
        roof_delta=5.0,
        hoa_rental_ban=True,
    )
    plan = engine.evaluate(risky_packet)
    action_types = {a.action_type for a in plan.actions}
    assert "REJECT_UNDERWRITING_MATH" in action_types
    assert "FLAG_DISCLOSURE_CONTRADICTION" in action_types
    assert "ESCALATE_FLOOD_ZONE_RISK" in action_types

    fema_action = next(a for a in plan.actions if a.action_type == "ESCALATE_FLOOD_ZONE_RISK")
    assert fema_action.risk_score == 4

    # Missing or corrupted catalog raises CatalogNotFoundError and routes to fallback
    missing_path = tmp_path / "missing_thresholds.json"
    with pytest.raises(CatalogNotFoundError):
        load_underwriting_thresholds(missing_path)

    corrupt_path = tmp_path / "corrupt.json"
    corrupt_path.write_text("{not-valid-json", encoding="utf-8")
    with pytest.raises(CatalogNotFoundError):
        load_underwriting_thresholds(corrupt_path)

    thresholds, used_fallback = load_thresholds_with_fallback(corrupt_path)
    assert used_fallback is True
    assert thresholds.min_cap_rate_pct == 5.5
    fallback_engine = DeterministicHeuristicsEngine(catalog_path=corrupt_path)
    assert fallback_engine.used_fallback_thresholds is True


# ---------------------------------------------------------------------------
# 9.5, 9.8, 9.17: Quarantine, Deterministic Overwrite, PII Redaction
# ---------------------------------------------------------------------------


def test_quarantine_deterministic_overwrite_and_pii_masking() -> None:
    """Verify quarantine rules, execution_payload overwrite, and PII redaction."""
    engine = GuardrailEngine(signing_secret="phase9-secret", environment="production")

    # 1. Invalid action enum via model_construct
    invalid_action = DealAction.model_construct(
        action_type="BYPASS_CLOSING_CONTROLS",
        risk_score=1,
        rationale="Hallucinated action",
        citations=[],
        mitigations=[],
        rollback_steps=[],
        quarantined=False,
        quarantine_reason=None,
    )
    # 2. Risk >= 3 without rollback_steps
    unmitigated_high_risk = DealAction(
        action_type="FLAG_DISCLOSURE_CONTRADICTION",
        risk_score=4,
        rationale="Seller SSN 123-45-6789 and Acct 9876543210 emailed to buyer@example.com",
        mitigations=["Require seller cure"],
        rollback_steps=[],
    )

    plan = _sample_plan(
        actions=[unmitigated_high_risk, invalid_action],
        execution_payload={
            "crm_sync_payload": {"evil_override": True},
            "broker_escalation_notice": {"bypass": True},
            "rollback": {"steps": ["do nothing"]},
        },
    )
    signed = engine.apply(plan)
    assert signed.actions[0].quarantined is True
    assert signed.actions[0].quarantine_reason == "MISSING_MANDATORY_ROLLBACK"
    assert signed.actions[1].quarantined is True
    assert signed.actions[1].quarantine_reason == "INVALID_ACTION_ENUM_TYPE"

    # LLM-hallucinated execution_payload keys must be completely overwritten
    crm = signed.execution_payload["crm_sync_payload"]
    notice = signed.execution_payload["broker_escalation_notice"]
    rollback = signed.execution_payload["rollback"]
    assert "evil_override" not in crm
    assert crm["target_stage"] == "QUARANTINED_BROKER_REVIEW"
    assert crm["pii_masked"] is True
    assert "123-45-6789" not in notice["sanitized_summary"]
    assert "9876543210" not in notice["sanitized_summary"]
    assert "buyer@example.com" not in notice["sanitized_summary"]
    assert "***-**-****" in notice["sanitized_summary"]
    assert len(rollback["steps"]) >= 1

    with pytest.raises(ValueError, match="deal_id"):
        build_crm_sync_payload("   ", "APPROVE_DEAL_BRIEF", False)
    with pytest.raises(ValueError, match="Unallowlisted"):
        build_broker_escalation_notice("deal-1", "UNKNOWN_ACTION", 3, True)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 9.6, 9.12, 9.16, 9.19, 9.20: Gemini Schema Sanitizer, 8192 Cap, RAM Watchdog, <think>
# ---------------------------------------------------------------------------


def _assert_gemini_protobuf_allowlist(node: Any) -> None:
    if isinstance(node, list):
        for item in node:
            _assert_gemini_protobuf_allowlist(item)
    elif isinstance(node, dict):
        assert "$defs" not in node
        assert "$ref" not in node
        assert "anyOf" not in node
        assert "$schema" not in node
        assert "additionalProperties" not in node
        assert "minimum" not in node
        assert "maximum" not in node
        for key, value in node.items():
            assert key in ALLOWED_GEMINI_FIELDS, f"Disallowed schema field: {key}"
            if key == "properties" and isinstance(value, dict):
                assert "execution_payload" not in value
                for prop_val in value.values():
                    _assert_gemini_protobuf_allowlist(prop_val)
            elif key == "required" and isinstance(value, list):
                assert "execution_payload" not in value
            elif key == "items":
                _assert_gemini_protobuf_allowlist(value)


def test_gemini_schema_sanitizer_protobuf_preflight_and_ram_watchdog() -> None:
    """Verify OpenAPI 3.0 schema sanitization, 8192 token cap, and 1750MB RAM watchdog."""
    schema = clean_gemini_schema(DealBriefPlan)
    _assert_gemini_protobuf_allowlist(schema)

    # Check anyOf nullable collapse on DealAction.quarantine_reason
    action_props = schema["properties"]["actions"]["items"]["properties"]
    assert action_props["quarantine_reason"]["type"] == "string"
    assert action_props["quarantine_reason"]["nullable"] is True

    settings = Settings(gemini_api_key="test-key", openrouter_api_key="")
    client = GeminiReasonerClient(settings, memory_mb_provider=lambda: 1800.0)
    gen_cfg = client.build_generation_config()
    assert gen_cfg["maxOutputTokens"] == 8192
    assert gen_cfg["thinkingConfig"]["thinkingBudget"] == 2048

    import asyncio

    packet = _sample_packet()
    plan = asyncio.run(client.evaluate(packet))
    # RAM >= 1750MB dropped Gemini and cascaded through OpenRouter (no key) -> deterministic
    assert plan.engine_tier == "deterministic"


def test_openrouter_strips_think_blocks_and_code_fences() -> None:
    """Verify <think> reasoning tags and markdown code fences are stripped before JSON parse."""
    raw = '<think>\ninternal chain of thought\n</think>\n```json\n{"ok": true}\n```'
    assert strip_think_blocks(raw) == '{"ok": true}'

    settings = Settings(openrouter_api_key="or-test-key")
    valid_plan_json = _sample_plan().model_dump_json()

    async def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": f"<think>reasoning</think>\n```json\n{valid_plan_json}\n```"
                        }
                    }
                ]
            },
        )

    import asyncio

    async def _run() -> DealBriefPlan:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
            or_client = OpenRouterFallbackClient(settings, http_client=http_client)
            return await or_client.evaluate(_sample_packet())

    result = asyncio.run(_run())
    assert result.engine_tier == "openrouter"


# ---------------------------------------------------------------------------
# 9.7, 9.14, 9.15: Durability Guide, Query-Param Advisory & Repo Hygiene
# ---------------------------------------------------------------------------


def test_durability_guide_advisory_and_gitignore_hygiene() -> None:
    """Verify multi-cloud ledger guide, query-param advisory, and .env gitignore rules."""
    repo_root = Path(__file__).resolve().parent.parent
    guide = (repo_root / "docs" / "EPHEMERAL_LEDGER_AND_PGVECTOR_GUIDE.md").read_text(
        encoding="utf-8"
    )
    assert "Amazon EFS" in guide
    assert "Azure Files" in guide
    assert "Cloud Filestore" in guide
    assert "apiKey" in guide

    gitignore = (repo_root / ".gitignore").read_text(encoding="utf-8")
    assert ".env\n" in gitignore or ".env\r\n" in gitignore
    assert "!.env.example" in gitignore
