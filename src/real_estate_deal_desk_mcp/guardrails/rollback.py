"""Deterministic rollback synthesis for deal desk actions."""

from __future__ import annotations

from typing import Any

from real_estate_deal_desk_mcp.models.enums import (
    ACTION_TYPE_ALLOWLIST,
    ActionType,
    normalize_identifier,
)

_ROLLBACK_TEMPLATES: dict[ActionType, list[str]] = {
    "APPROVE_DEAL_BRIEF": [
        "Revert CRM deal stage to UNDERWRITING_PENDING",
        "Withdraw automated approval notification from deal ledger",
    ],
    "FLAG_DISCLOSURE_CONTRADICTION": [
        "Clear disclosure hold flag in CRM",
        "Restore prior inspection review state in deal ledger",
    ],
    "ESCALATE_FLOOD_ZONE_RISK": [
        "Rescind FEMA flood zone escalation ticket",
        "Restore deal stage to COMPLIANCE_REVIEW",
    ],
    "REJECT_UNDERWRITING_MATH": [
        "Reopen rejected deal record in CRM",
        "Reset underwriting status to MANUAL_RECALCULATION",
    ],
    "QUARANTINE_FOR_BROKER_REVIEW": [
        "Release broker quarantine lock after manual sign-off",
        "Restore deal stage to INTAKE_REVIEW",
    ],
}


def synthesize_rollback_steps(action_type: ActionType) -> list[str]:
    """Return deterministic rollback steps for an allowlisted ActionType."""
    if action_type not in ACTION_TYPE_ALLOWLIST:
        raise ValueError(f"Unallowlisted action_type: {action_type!r}")
    return list(_ROLLBACK_TEMPLATES[action_type])


def build_rollback_payload(deal_id: str, action_type: ActionType) -> dict[str, Any]:
    """Build deterministic rollback execution payload."""
    normalized_id = normalize_identifier(deal_id)
    if not normalized_id:
        raise ValueError("deal_id must be a non-empty identifier.")
    if action_type not in ACTION_TYPE_ALLOWLIST:
        raise ValueError(f"Unallowlisted action_type: {action_type!r}")
    return {
        "deal_id": normalized_id,
        "action_type": action_type,
        "steps": synthesize_rollback_steps(action_type),
    }
