"""Pydantic v2 contracts for audit ledger events and RAG ingestion results."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from real_estate_deal_desk_mcp.models.enums import (
    ActionType,
    EngineTier,
    normalize_identifier,
)


class AuditLedgerEntry(BaseModel):
    """Immutable audit ledger record persisted to SQLite WAL and JSONL."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    event_id: str = Field(min_length=1)
    plan_id: str = Field(min_length=1)
    deal_id: str = Field(min_length=1)
    event_type: str = Field(min_length=1)
    action_type: ActionType
    risk_score: int = Field(ge=1, le=5)
    quarantined: bool
    engine_tier: EngineTier
    timestamp_utc: datetime

    @field_validator("event_id", "plan_id", "deal_id")
    @classmethod
    def _normalize_ids(cls, value: str) -> str:
        return normalize_identifier(value)

    @field_validator("timestamp_utc")
    @classmethod
    def _ensure_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class AuditSummary(BaseModel):
    """Cumulative audit ledger summary metrics."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    total_events: int = Field(ge=0)
    quarantined_count: int = Field(ge=0)
    approved_count: int = Field(ge=0)
    rejected_count: int = Field(ge=0)
    flagged_count: int = Field(ge=0)
    escalated_count: int = Field(ge=0)


class IngestionResult(BaseModel):
    """Hybrid RAG ingestion outcome."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    deal_id: str = Field(min_length=1)
    chunks_ingested: int = Field(ge=0)
    doc_types: list[str] = Field(default_factory=list)
    status: Literal["ingested", "skipped"]

    @field_validator("deal_id")
    @classmethod
    def _normalize_deal_id(cls, value: str) -> str:
        return normalize_identifier(value)
