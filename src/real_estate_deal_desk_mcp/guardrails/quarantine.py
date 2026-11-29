"""Fail-closed quarantine validation for proposed deal actions."""

from __future__ import annotations

from real_estate_deal_desk_mcp.models.enums import ACTION_TYPE_ALLOWLIST
from real_estate_deal_desk_mcp.models.remediation import DealAction

INVALID_ACTION_REASON = "INVALID_ACTION_ENUM_TYPE"
MISSING_ROLLBACK_REASON = "MISSING_MANDATORY_ROLLBACK"
HIGH_RISK_THRESHOLD = 3


def validate_and_quarantine(action: DealAction) -> DealAction:
    """Enforce ActionType allowlist and mandatory rollback/mitigation for risk >= 3."""
    if action.action_type not in ACTION_TYPE_ALLOWLIST:
        return action.model_copy(
            update={"quarantined": True, "quarantine_reason": INVALID_ACTION_REASON}
        )

    has_mitigations = any(item.strip() for item in action.mitigations)
    has_rollback = any(item.strip() for item in action.rollback_steps)
    if action.risk_score >= HIGH_RISK_THRESHOLD and (not has_mitigations or not has_rollback):
        return action.model_copy(
            update={"quarantined": True, "quarantine_reason": MISSING_ROLLBACK_REASON}
        )

    return action
