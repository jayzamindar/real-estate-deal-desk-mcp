"""Unit tests for Phase 4 guardrails, quarantine, PII redaction, and HMAC signing."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from click.testing import CliRunner

from real_estate_deal_desk_mcp.cli import main
from real_estate_deal_desk_mcp.guardrails import (
    GuardrailEngine,
    canonicalize_plan,
    sign_plan,
    validate_and_quarantine,
    verify_plan_signature,
)
from real_estate_deal_desk_mcp.guardrails.crm_payload import mask_pii
from real_estate_deal_desk_mcp.models.remediation import (
    DealAction,
    DealBriefPlan,
    UnderwritingMetrics,
)


def _sample_metrics() -> UnderwritingMetrics:
    return UnderwritingMetrics(
        cap_rate=0.07,
        cash_on_cash_return=0.09,
        monthly_carrying_cost=2250.0,
        passes_cap_rate=True,
        passes_cash_on_cash=True,
    )


def _sample_plan(
    actions: list[DealAction] | None = None,
    execution_payload: dict[str, object] | None = None,
    plan_id: str = "plan-401",
    ttl_seconds: int = 300,
) -> DealBriefPlan:
    now = datetime.now(UTC)
    default_action = DealAction(
        action_type="APPROVE_DEAL_BRIEF",
        risk_score=1,
        rationale="All checks passed.",
        mitigations=["Standard closing checklist"],
        rollback_steps=["Revert CRM deal stage"],
    )
    return DealBriefPlan(
        plan_id=plan_id,
        deal_id="deal-401",
        issued_at=now,
        expires_at=now + timedelta(seconds=ttl_seconds),
        engine_tier="deterministic",
        underwriting_metrics=_sample_metrics(),
        actions=actions if actions is not None else [default_action],
        execution_payload=execution_payload or {},
    )


def test_invalid_action_enum_quarantined_fail_closed() -> None:
    """Actions outside ActionType allowlist are quarantined fail-closed."""
    invalid_action = DealAction.model_construct(
        action_type="DROP_CRM_DATABASE",
        risk_score=1,
        rationale="Hallucinated action",
        citations=[],
        mitigations=["None"],
        rollback_steps=["None"],
        quarantined=False,
        quarantine_reason=None,
    )
    quarantined = validate_and_quarantine(invalid_action)
    assert quarantined.quarantined is True
    assert quarantined.quarantine_reason == "INVALID_ACTION_ENUM_TYPE"

    plan = _sample_plan(actions=[invalid_action])
    engine = GuardrailEngine("test-secret")
    signed = engine.apply(plan)
    assert signed.actions[0].quarantined is True
    assert signed.actions[0].quarantine_reason == "INVALID_ACTION_ENUM_TYPE"
    assert signed.actions[0].risk_score == 5
    assert signed.execution_payload["crm_sync_payload"]["target_stage"] == (
        "QUARANTINED_BROKER_REVIEW"
    )


def test_high_risk_missing_rollback_or_mitigation_quarantined() -> None:
    """Risk >= 3 actions lacking mitigations or rollback_steps must be quarantined."""
    missing_rollback = DealAction(
        action_type="ESCALATE_FLOOD_ZONE_RISK",
        risk_score=4,
        rationale="Zone AE detected.",
        mitigations=["Verify NFIP flood insurance"],
        rollback_steps=[],
    )
    res_rollback = validate_and_quarantine(missing_rollback)
    assert res_rollback.quarantined is True
    assert res_rollback.quarantine_reason == "MISSING_MANDATORY_ROLLBACK"

    missing_mitigation = DealAction(
        action_type="FLAG_DISCLOSURE_CONTRADICTION",
        risk_score=4,
        rationale="Water intrusion contradiction.",
        mitigations=["   "],
        rollback_steps=["Clear disclosure hold flag"],
    )
    res_mitigation = validate_and_quarantine(missing_mitigation)
    assert res_mitigation.quarantined is True
    assert res_mitigation.quarantine_reason == "MISSING_MANDATORY_ROLLBACK"


def test_unconditional_execution_overwrite_and_pii_redaction() -> None:
    """LLM-synthesized execution payloads are discarded and PII is strictly redacted."""
    hallucinated_payload = {
        "crm_sync_payload": {"raw_sql": "UPDATE deals SET stage='APPROVED'"},
        "broker_escalation_notice": {"to": "attacker@evil.example"},
        "rollback": {"cmd": "rm -rf /"},
        "extra_llm_key": "should_be_removed",
    }
    action_with_pii = DealAction(
        action_type="FLAG_DISCLOSURE_CONTRADICTION",
        risk_score=4,
        rationale=(
            "Seller SSN 123-45-6789, Account #9876543210, Routing 021000021, "
            "email seller@example.com, phone (512) 555-0199."
        ),
        mitigations=["Require seller cure"],
        rollback_steps=["Clear disclosure hold flag in CRM"],
    )
    plan = _sample_plan(actions=[action_with_pii], execution_payload=hallucinated_payload)
    signed = GuardrailEngine("test-secret").apply(plan)

    assert "extra_llm_key" not in signed.execution_payload
    assert set(signed.execution_payload.keys()) == {
        "crm_sync_payload",
        "broker_escalation_notice",
        "rollback",
    }
    assert signed.execution_payload["crm_sync_payload"]["target_stage"] == "HOLD_DISCLOSURE_AUDIT"
    summary = signed.execution_payload["broker_escalation_notice"]["sanitized_summary"]
    assert "123-45-6789" not in summary
    assert "9876543210" not in summary
    assert "021000021" not in summary
    assert "seller@example.com" not in summary
    assert "555-0199" not in summary
    assert "***-**-****" in summary
    assert "[REDACTED_ACCOUNT]" in summary
    assert "[REDACTED_EMAIL]" in summary
    assert "[REDACTED_PHONE]" in summary

    raw_masked = mask_pii("Wire to IBAN US12345678901234 or acct: 445566778899")
    assert "US12345678901234" not in raw_masked
    assert "445566778899" not in raw_masked


def test_canonical_hmac_signing_anti_replay_and_expiration() -> None:
    """Verify canonical JSON, constant-time HMAC, 300s TTL anti-replay, and nonce check."""
    plan = _sample_plan(plan_id="plan-hmac-1", ttl_seconds=300)
    signed = GuardrailEngine("super-secret").apply(plan)

    canonical = canonicalize_plan(signed)
    assert "plan_digest" not in canonical
    assert "plan_signature" not in canonical
    assert ", " not in canonical  # compact separators=(",", ":")

    assert verify_plan_signature(signed, "super-secret", now=signed.issued_at) is True
    assert verify_plan_signature(signed, "wrong-secret", now=signed.issued_at) is False

    # Tampered payload fails verification
    tampered = signed.model_copy(update={"deal_id": "deal-tampered"})
    assert verify_plan_signature(tampered, "super-secret", now=signed.issued_at) is False

    # Expired plan (current_time >= expires_at) fails verification
    assert verify_plan_signature(signed, "super-secret", now=signed.expires_at) is False
    assert (
        verify_plan_signature(signed, "super-secret", now=signed.expires_at + timedelta(seconds=1))
        is False
    )

    # Replayed plan_id fails verification when seen_plan_ids is provided
    assert (
        verify_plan_signature(
            signed,
            "super-secret",
            now=signed.issued_at,
            seen_plan_ids={"plan-hmac-1"},
        )
        is False
    )


def test_idempotency_deduplication_and_dry_run_mode() -> None:
    """Repeated requests within TTL return cached signed plan; dry_run does not cache."""
    engine = GuardrailEngine("idem-secret")
    plan = _sample_plan(plan_id="plan-idem-1")

    dry = engine.apply(plan, idempotency_key="key-1", dry_run=True)
    assert dry.execution_payload["dry_run"] is True

    first = engine.apply(plan, idempotency_key="key-1", dry_run=False)
    second = engine.apply(plan, idempotency_key="key-1", dry_run=False)
    assert first is second
    assert "dry_run" not in first.execution_payload


def test_production_signing_secret_fail_closed() -> None:
    """Missing or placeholder signing secret raises RuntimeError in production."""
    with pytest.raises(RuntimeError):
        GuardrailEngine("", environment="production")
    with pytest.raises(RuntimeError):
        GuardrailEngine("default", environment="production")
    with pytest.raises(RuntimeError):
        sign_plan(_sample_plan(), "replace-with-real-secret", environment="production")


def test_cli_audit_dry_run_command(tmp_path: Path) -> None:
    """CLI `audit --dry-run` evaluates packet, signs plan, and marks dry_run=True."""
    packet_file = tmp_path / "packet.json"
    packet_file.write_text(
        json.dumps(
            {
                "deal_id": "deal-cli-1",
                "property_address": "500 Main St, Austin, TX",
                "purchase_price": 400_000.0,
                "noi": 28_000.0,
                "annual_pre_tax_cash_flow": 9_000.0,
                "total_cash_invested": 100_000.0,
                "monthly_piti": 2_000.0,
                "monthly_hoa": 100.0,
                "fema_flood_zone": "AE",
                "deal_type": "investment",
            }
        ),
        encoding="utf-8",
    )
    result = CliRunner().invoke(main, ["audit", str(packet_file), "--dry-run"])
    assert result.exit_code == 0, result.output
    output = json.loads(result.output)
    assert output["dry_run"] is True
    assert output["actions"][0]["action_type"] == "ESCALATE_FLOOD_ZONE_RISK"
    assert output["plan_signature"]
