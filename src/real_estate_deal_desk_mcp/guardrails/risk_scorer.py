"""Calibrated 1-5 safety risk scoring for proposed deal desk actions."""

from __future__ import annotations

from real_estate_deal_desk_mcp.models.enums import ACTION_TYPE_ALLOWLIST

_RISK_SCORE_MAP: dict[str, int] = {
    "APPROVE_DEAL_BRIEF": 1,
    "REJECT_UNDERWRITING_MATH": 3,
    "FLAG_DISCLOSURE_CONTRADICTION": 4,
    "ESCALATE_FLOOD_ZONE_RISK": 4,
    "QUARANTINE_FOR_BROKER_REVIEW": 5,
}


def score_action_risk(action_type: str) -> int:
    """Return calibrated 1-5 safety risk score; unknown actions score 5 (max risk)."""
    if action_type not in ACTION_TYPE_ALLOWLIST:
        return 5
    return _RISK_SCORE_MAP[action_type]
