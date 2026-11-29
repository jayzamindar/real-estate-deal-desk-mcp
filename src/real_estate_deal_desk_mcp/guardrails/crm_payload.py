"""Deterministic CRM sync and broker escalation notice templates with PII masking."""

from __future__ import annotations

import re
from typing import Any

from real_estate_deal_desk_mcp.models.enums import (
    ACTION_TYPE_ALLOWLIST,
    ActionType,
    normalize_identifier,
)

_SSN_PATTERN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_SSN_SPACED_OR_LABELED_PATTERN = re.compile(
    r"(?i)(?:\bssn[\s#:=-]*\d{9}\b|\b\d{3}\s\d{2}\s\d{4}\b)"
)
_EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_PATTERN = re.compile(r"\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b")
_LABELED_BANK_ACCOUNT_PATTERN = re.compile(
    r"(?i)\b(?:acct|account|routing|aba|iban)[\s#:=-]*[A-Z0-9-]{4,20}\b"
)
_RAW_BANK_ACCOUNT_PATTERN = re.compile(r"\b\d{8,17}\b")

_CRM_STAGE_MAP: dict[ActionType, str] = {
    "APPROVE_DEAL_BRIEF": "APPROVED_FOR_CLOSING",
    "FLAG_DISCLOSURE_CONTRADICTION": "HOLD_DISCLOSURE_AUDIT",
    "ESCALATE_FLOOD_ZONE_RISK": "HOLD_FLOOD_COMPLIANCE",
    "REJECT_UNDERWRITING_MATH": "REJECTED_UNDERWRITING",
    "QUARANTINE_FOR_BROKER_REVIEW": "QUARANTINED_BROKER_REVIEW",
}


def mask_pii(text: str) -> str:
    """Redact SSNs, bank/routing accounts, emails, and phone numbers from outbound notices."""
    masked = _SSN_PATTERN.sub("***-**-****", text)
    masked = _SSN_SPACED_OR_LABELED_PATTERN.sub("***-**-****", masked)
    masked = _EMAIL_PATTERN.sub("[REDACTED_EMAIL]", masked)
    masked = _PHONE_PATTERN.sub("[REDACTED_PHONE]", masked)
    masked = _LABELED_BANK_ACCOUNT_PATTERN.sub("[REDACTED_ACCOUNT]", masked)
    return _RAW_BANK_ACCOUNT_PATTERN.sub("[REDACTED_ACCOUNT]", masked)


def build_crm_sync_payload(
    deal_id: str,
    action_type: ActionType,
    quarantined: bool,
) -> dict[str, Any]:
    """Generate a deterministic, PII-free CRM stage synchronization payload."""
    normalized_id = normalize_identifier(deal_id)
    if not normalized_id:
        raise ValueError("deal_id must be a non-empty identifier.")
    if action_type not in ACTION_TYPE_ALLOWLIST:
        raise ValueError(f"Unallowlisted action_type: {action_type!r}")
    stage = "QUARANTINED_BROKER_REVIEW" if quarantined else _CRM_STAGE_MAP[action_type]
    return {
        "deal_id": normalized_id,
        "target_stage": stage,
        "action_type": action_type,
        "quarantined": quarantined,
        "pii_masked": True,
    }


def build_broker_escalation_notice(
    deal_id: str,
    action_type: ActionType,
    risk_score: int,
    quarantined: bool,
    summary: str = "",
) -> dict[str, Any]:
    """Generate a deterministic broker escalation notice with PII masking."""
    normalized_id = normalize_identifier(deal_id)
    if not normalized_id:
        raise ValueError("deal_id must be a non-empty identifier.")
    if action_type not in ACTION_TYPE_ALLOWLIST:
        raise ValueError(f"Unallowlisted action_type: {action_type!r}")
    return {
        "deal_id": normalized_id,
        "action_type": action_type,
        "risk_score": risk_score,
        "escalation_required": quarantined or risk_score >= 3,
        "sanitized_summary": mask_pii(summary),
    }
