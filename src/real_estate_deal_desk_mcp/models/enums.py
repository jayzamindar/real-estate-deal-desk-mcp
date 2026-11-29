"""Canonical enums, type aliases, and Unicode NFKC normalization helpers."""

from __future__ import annotations

import unicodedata
from typing import Literal

ActionType = Literal[
    "APPROVE_DEAL_BRIEF",
    "FLAG_DISCLOSURE_CONTRADICTION",
    "ESCALATE_FLOOD_ZONE_RISK",
    "REJECT_UNDERWRITING_MATH",
    "QUARANTINE_FOR_BROKER_REVIEW",
]

ACTION_TYPE_ALLOWLIST: frozenset[str] = frozenset(
    {
        "APPROVE_DEAL_BRIEF",
        "FLAG_DISCLOSURE_CONTRADICTION",
        "ESCALATE_FLOOD_ZONE_RISK",
        "REJECT_UNDERWRITING_MATH",
        "QUARANTINE_FOR_BROKER_REVIEW",
    }
)

EngineTier = Literal["gemini", "openrouter", "deterministic"]
DealType = Literal["investment", "primary_residence"]


def normalize_identifier(value: str) -> str:
    """Normalize identifiers and principal names using NFKC + strip + casefold."""
    return unicodedata.normalize("NFKC", value).strip().casefold()
