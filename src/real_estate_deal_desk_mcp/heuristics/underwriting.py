"""Deterministic real estate underwriting math and threshold catalog loader."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from real_estate_deal_desk_mcp.config import CatalogNotFoundError
from real_estate_deal_desk_mcp.models.deal_packet import DealPacket
from real_estate_deal_desk_mcp.models.enums import normalize_identifier
from real_estate_deal_desk_mcp.models.remediation import UnderwritingMetrics

logger = logging.getLogger(__name__)


class UnderwritingThresholds(BaseModel):
    """Underwriting threshold configuration loaded from JSON catalog."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    min_cap_rate_pct: float = Field(default=5.5, gt=0.0, le=100.0)
    min_cash_on_cash_pct: float = Field(default=7.0, gt=0.0, le=100.0)
    max_roof_age_delta_years: float = Field(default=3.0, ge=0.0)
    high_risk_fema_zones: tuple[str, ...] = ("AE", "VE")

    @field_validator("high_risk_fema_zones", mode="before")
    @classmethod
    def _normalize_zones(cls, value: object) -> tuple[str, ...]:
        if isinstance(value, (list, tuple, set, frozenset)):
            normalized = tuple(
                normalize_identifier(str(item)).upper() for item in value if str(item).strip()
            )
            if not normalized:
                raise ValueError("high_risk_fema_zones must contain at least one zone.")
            return normalized
        raise ValueError("high_risk_fema_zones must be a sequence of FEMA zone codes.")

    @property
    def min_cap_rate(self) -> float:
        """Return minimum Cap Rate as a decimal ratio (e.g. 0.055 for 5.5%)."""
        return self.min_cap_rate_pct / 100.0

    @property
    def min_cash_on_cash(self) -> float:
        """Return minimum Cash-on-Cash Return as a decimal ratio (e.g. 0.070 for 7.0%)."""
        return self.min_cash_on_cash_pct / 100.0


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


def load_thresholds_with_fallback(catalog_path: Path) -> tuple[UnderwritingThresholds, bool]:
    """Load thresholds from catalog, routing to offline fallback on CatalogNotFoundError."""
    try:
        return load_underwriting_thresholds(catalog_path), False
    except CatalogNotFoundError as exc:
        logger.warning(
            "Routing to offline fallback underwriting thresholds due to catalog error: %s",
            exc,
        )
        return UnderwritingThresholds(), True


def compute_underwriting_metrics(
    packet: DealPacket,
    thresholds: UnderwritingThresholds | None = None,
) -> UnderwritingMetrics:
    """Compute Cap Rate, Cash-on-Cash Return, and Monthly PITI + HOA deterministically."""
    active_thresholds = thresholds or UnderwritingThresholds()
    cap_rate = packet.noi / packet.purchase_price
    cash_on_cash = packet.annual_pre_tax_cash_flow / packet.total_cash_invested
    monthly_carrying_cost = packet.monthly_piti + packet.monthly_hoa

    if normalize_identifier(packet.deal_type) == "investment":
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
