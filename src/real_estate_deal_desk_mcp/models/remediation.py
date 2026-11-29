"""Pydantic v2 contracts for deal actions, underwriting metrics, and signed plans."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from real_estate_deal_desk_mcp.models.enums import (
    ActionType,
    EngineTier,
    normalize_identifier,
)

MAX_PLAN_TTL_SECONDS = 300


class UnderwritingMetrics(BaseModel):
    """Deterministic underwriting math outputs."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cap_rate: float
    cash_on_cash_return: float
    monthly_carrying_cost: float = Field(ge=0.0)
    passes_cap_rate: bool
    passes_cash_on_cash: bool


class DealAction(BaseModel):
    """Proposed deal desk action with calibrated risk score and quarantine state."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    action_type: ActionType
    risk_score: int = Field(ge=1, le=5)
    rationale: str = Field(min_length=1)
    citations: list[str] = Field(default_factory=list)
    mitigations: list[str] = Field(default_factory=list)
    rollback_steps: list[str] = Field(default_factory=list)
    quarantined: bool = False
    quarantine_reason: str | None = None


class DealBriefPlan(BaseModel):
    """Cryptographically sealed deal brief remediation plan."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    plan_id: str = Field(min_length=1)
    deal_id: str = Field(min_length=1)
    issued_at: datetime
    expires_at: datetime
    engine_tier: EngineTier
    underwriting_metrics: UnderwritingMetrics
    actions: list[DealAction] = Field(default_factory=list)
    execution_payload: dict[str, Any] = Field(default_factory=dict)
    plan_digest: str = ""
    plan_signature: str = ""

    @field_validator("plan_id", "deal_id")
    @classmethod
    def _normalize_ids(cls, value: str) -> str:
        return normalize_identifier(value)

    @field_validator("issued_at", "expires_at")
    @classmethod
    def _require_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _validate_ttl(self) -> DealBriefPlan:
        ttl = (self.expires_at - self.issued_at).total_seconds()
        if ttl <= 0:
            raise ValueError("expires_at must be strictly after issued_at.")
        if ttl > MAX_PLAN_TTL_SECONDS:
            raise ValueError(f"Plan TTL ({ttl}s) exceeds maximum {MAX_PLAN_TTL_SECONDS}s.")
        return self
