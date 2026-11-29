"""Deterministic real estate underwriting math and threshold catalog loader."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from real_estate_deal_desk_mcp.config import CatalogNotFoundError
from real_estate_deal_desk_mcp.models.deal_packet import DealPacket
from real_estate_deal_desk_mcp.models.remediation import UnderwritingMetrics


class UnderwritingThresholds(BaseModel):
    """Underwriting threshold configuration loaded from JSON catalog."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    min_cap_rate: float = Field(default=0.055, ge=0.0, le=1.0)
    min_cash_on_cash: float = Field(default=0.070, ge=0.0, le=1.0)
    max_roof_age_delta_years: float = Field(default=3.0, ge=0.0)


def load_underwriting_thresholds(catalog_path: Path) -> UnderwritingThresholds:
    """Load thresholds from JSON catalog; raise CatalogNotFoundError on any failure."""
    if not catalog_path.is_file():
        raise CatalogNotFoundError(f"Underwriting catalog not found at {catalog_path}")
    try:
        raw_text = catalog_path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
        return UnderwritingThresholds.model_validate(data)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValidationError) as exc:
        raise CatalogNotFoundError(
            f"Underwriting catalog at {catalog_path} is unreadable or invalid: {exc}"
        ) from exc


def compute_underwriting_metrics(
    packet: DealPacket,
    thresholds: UnderwritingThresholds | None = None,
) -> UnderwritingMetrics:
    """Compute Cap Rate, Cash-on-Cash Return, and Monthly PITI + HOA deterministically."""
    active_thresholds = thresholds or UnderwritingThresholds()
    cap_rate = packet.noi / packet.purchase_price
    cash_on_cash = packet.annual_pre_tax_cash_flow / packet.total_cash_invested
    monthly_carrying_cost = packet.monthly_piti + packet.monthly_hoa

    if packet.deal_type == "investment":
        passes_cap = cap_rate >= active_thresholds.min_cap_rate
        passes_coc = cash_on_cash >= active_thresholds.min_cash_on_cash
    else:
        passes_cap = True
        passes_coc = True

    return UnderwritingMetrics(
        cap_rate=round(cap_rate, 6),
        cash_on_cash_return=round(cash_on_cash, 6),
        monthly_carrying_cost=round(monthly_carrying_cost, 2),
        passes_cap_rate=passes_cap,
        passes_cash_on_cash=passes_coc,
    )
