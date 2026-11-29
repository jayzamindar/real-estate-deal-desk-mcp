"""Baseline contract, schema, normalization, and import unit tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from real_estate_deal_desk_mcp.config import CatalogNotFoundError, Settings
from real_estate_deal_desk_mcp.guardrails import (
    GuardrailEngine,
    score_action_risk,
    verify_plan_signature,
)
from real_estate_deal_desk_mcp.heuristics import (
    DeterministicHeuristicsEngine,
    load_underwriting_thresholds,
)
from real_estate_deal_desk_mcp.ledger import AuditLedgerStore
from real_estate_deal_desk_mcp.mcp import create_app, handle_jsonrpc_request
from real_estate_deal_desk_mcp.models import (
    ACTION_TYPE_ALLOWLIST,
    AuditLedgerEntry,
    DealAction,
    DealBriefPlan,
    DealPacket,
    HomeInspection,
    SellerDisclosure,
    UnderwritingMetrics,
    normalize_identifier,
)
from real_estate_deal_desk_mcp.observability import SensitiveQueryParamFilter, TelemetryManager
from real_estate_deal_desk_mcp.rag import HybridRAGStore, build_chunks_from_packet
from real_estate_deal_desk_mcp.reasoner import (
    GeminiReasonerClient,
    OpenRouterFallbackClient,
    clean_gemini_schema,
    strip_think_blocks,
)


def _sample_packet() -> DealPacket:
    return DealPacket(
        deal_id="DEAL-2026-001",
        property_address="123 Main St, Austin, TX",
        purchase_price=400_000.0,
        noi=28_000.0,
        annual_pre_tax_cash_flow=9_000.0,
        total_cash_invested=100_000.0,
        monthly_piti=2_100.0,
        monthly_hoa=150.0,
        fema_flood_zone="X",
        deal_type="investment",
    )


def test_package_imports_and_allowlist() -> None:
    """Verify core modules import cleanly and ActionType allowlist has 5 canonical actions."""
    assert len(ACTION_TYPE_ALLOWLIST) == 5
    assert "APPROVE_DEAL_BRIEF" in ACTION_TYPE_ALLOWLIST
    assert "QUARANTINE_FOR_BROKER_REVIEW" in ACTION_TYPE_ALLOWLIST
    assert score_action_risk("APPROVE_DEAL_BRIEF") == 1
    assert score_action_risk("ESCALATE_FLOOD_ZONE_RISK") == 4
    assert score_action_risk("UNKNOWN_ACTION") == 5
    assert HybridRAGStore("postgresql://localhost/test").database_url.startswith("postgresql://")
    assert callable(handle_jsonrpc_request)
    assert callable(create_app)
    assert callable(strip_think_blocks)


def test_pydantic_extra_forbid_and_frozen() -> None:
    """Ensure Pydantic v2 contracts reject extra fields and are immutable."""
    with pytest.raises(ValidationError):
        DealPacket(
            deal_id="deal-1",
            property_address="100 Oak Ave",
            purchase_price=300_000.0,
            noi=20_000.0,
            annual_pre_tax_cash_flow=8_000.0,
            total_cash_invested=80_000.0,
            monthly_piti=1_800.0,
            unknown_field="forbidden",  # type: ignore[call-arg]
        )

    packet = _sample_packet()
    with pytest.raises(ValidationError):
        packet.purchase_price = 500_000.0  # type: ignore[misc]


def test_nfkc_normalization() -> None:
    """Verify Unicode NFKC normalization strips fullwidth homoglyphs and NBSP."""
    raw = " \uff24\uff25\uff21\uff2c\uff0d\uff11\u00a0"
    assert normalize_identifier(raw) == "deal-1"

    packet = DealPacket(
        deal_id=" \uff24\uff25\uff21\uff2c\uff0d\uff19\uff19\u00a0",
        property_address=" \uff11\uff10\uff10 Main St ",
        purchase_price=300_000.0,
        noi=21_000.0,
        annual_pre_tax_cash_flow=8_000.0,
        total_cash_invested=100_000.0,
        monthly_piti=1_700.0,
        fema_flood_zone="\uff41\uff45",
    )
    assert packet.deal_id == "deal-99"
    assert packet.property_address == "100 main st"
    assert packet.fema_flood_zone == "AE"


def test_deal_action_invalid_enum_rejected() -> None:
    """Verify invalid ActionType is rejected by Pydantic schema."""
    with pytest.raises(ValidationError):
        DealAction(
            action_type="DELETE_DATABASE",  # type: ignore[arg-type]
            risk_score=5,
            rationale="Invalid action",
        )


def test_deal_brief_plan_ttl_enforced() -> None:
    """Verify DealBriefPlan enforces strict > 0s and <= 300s TTL."""
    now = datetime.now(UTC)
    metrics = UnderwritingMetrics(
        cap_rate=0.07,
        cash_on_cash_return=0.09,
        monthly_carrying_cost=2250.0,
        passes_cap_rate=True,
        passes_cash_on_cash=True,
    )
    with pytest.raises(ValidationError):
        DealBriefPlan(
            plan_id="plan-1",
            deal_id="deal-1",
            issued_at=now,
            expires_at=now + timedelta(seconds=301),
            engine_tier="deterministic",
            underwriting_metrics=metrics,
        )

    with pytest.raises(ValidationError):
        DealBriefPlan(
            plan_id="plan-2",
            deal_id="deal-1",
            issued_at=now,
            expires_at=now,
            engine_tier="deterministic",
            underwriting_metrics=metrics,
        )


def test_production_secrets_fail_closed() -> None:
    """Verify Settings raises RuntimeError when production secrets are missing."""
    prod_settings = Settings(
        environment="production",
        plan_signing_secret="",
        real_estate_deal_desk_mcp_webhook_secret="",
        mcp_api_key="",
    )
    with pytest.raises(RuntimeError):
        prod_settings.validate_production_secrets()
    with pytest.raises(RuntimeError):
        prod_settings.validate_auth_config()


def test_heuristics_guardrails_and_signing_roundtrip(tmp_path: Path) -> None:
    """Verify deterministic evaluation, guardrail overwrite, HMAC signing, and ledger."""
    packet = _sample_packet().model_copy(
        update={
            "seller_disclosure": SellerDisclosure(water_intrusion_reported=False),
            "home_inspection": HomeInspection(water_intrusion_found=True),
        }
    )
    engine = DeterministicHeuristicsEngine()
    plan = engine.evaluate(packet, plan_id="plan-test-001")
    guardrails = GuardrailEngine("unit-test-secret-key")
    signed = guardrails.apply(plan)

    assert signed.actions[0].action_type == "FLAG_DISCLOSURE_CONTRADICTION"
    assert "crm_sync_payload" in signed.execution_payload
    assert "broker_escalation_notice" in signed.execution_payload
    assert "rollback" in signed.execution_payload
    assert verify_plan_signature(signed, "unit-test-secret-key") is True
    assert verify_plan_signature(signed, "wrong-secret") is False

    chunks = build_chunks_from_packet(packet)
    assert len(chunks) == 4

    ledger = AuditLedgerStore(tmp_path / "ledger.db", tmp_path / "logs")
    entry = AuditLedgerEntry(
        event_id="evt-1",
        plan_id=signed.plan_id,
        deal_id=signed.deal_id,
        event_type="plan_signed",
        action_type=signed.actions[0].action_type,
        risk_score=signed.actions[0].risk_score,
        quarantined=signed.actions[0].quarantined,
        engine_tier=signed.engine_tier,
        timestamp_utc=datetime.now(UTC),
    )
    ledger.append_event(entry)
    summary = ledger.get_summary()
    assert summary.total_events == 1
    assert summary.flagged_count == 1
    ledger.checkpoint("TRUNCATE")


def test_catalog_not_found_and_reasoner_helpers(tmp_path: Path) -> None:
    """Verify CatalogNotFoundError, schema sanitization, and telemetry shutdown."""
    with pytest.raises(CatalogNotFoundError):
        load_underwriting_thresholds(tmp_path / "missing.json")

    schema = clean_gemini_schema(DealBriefPlan)
    assert "execution_payload" not in schema.get("properties", {})

    settings = Settings()
    gemini = GeminiReasonerClient(settings)
    openrouter = OpenRouterFallbackClient(settings)
    assert gemini.model_name == "gemini-3.8-flash-high"
    assert gemini.build_generation_config()["maxOutputTokens"] <= 8192
    assert openrouter.model_name

    telemetry = TelemetryManager()
    assert telemetry.tracer is not None
    assert telemetry.meter is not None
    telemetry.shutdown()
    assert SensitiveQueryParamFilter() is not None
