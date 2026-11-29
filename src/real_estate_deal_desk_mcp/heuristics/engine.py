"""Deterministic offline heuristics engine (Tertiary evaluation tier)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from real_estate_deal_desk_mcp.guardrails.rollback import synthesize_rollback_steps
from real_estate_deal_desk_mcp.heuristics.contradiction_rules import (
    detect_disclosure_contradictions,
)
from real_estate_deal_desk_mcp.heuristics.geo_compliance import evaluate_flood_zone_risk
from real_estate_deal_desk_mcp.heuristics.underwriting import (
    UnderwritingThresholds,
    compute_underwriting_metrics,
    load_thresholds_with_fallback,
)
from real_estate_deal_desk_mcp.models.deal_packet import DealPacket
from real_estate_deal_desk_mcp.models.remediation import DealAction, DealBriefPlan


class DeterministicHeuristicsEngine:
    """100% offline deterministic underwriting, contradiction, and FEMA compliance engine."""

    def __init__(
        self,
        thresholds: UnderwritingThresholds | None = None,
        catalog_path: Path | None = None,
    ) -> None:
        if thresholds is not None:
            self._thresholds = thresholds
            self._used_fallback_thresholds = False
        elif catalog_path is not None:
            self._thresholds, self._used_fallback_thresholds = load_thresholds_with_fallback(
                catalog_path
            )
        else:
            self._thresholds = UnderwritingThresholds()
            self._used_fallback_thresholds = False

    @property
    def thresholds(self) -> UnderwritingThresholds:
        """Return the active underwriting thresholds."""
        return self._thresholds

    @property
    def used_fallback_thresholds(self) -> bool:
        """Return True if catalog loading failed and offline fallback thresholds were used."""
        return self._used_fallback_thresholds

    def evaluate(
        self,
        packet: DealPacket,
        plan_id: str | None = None,
        ttl_seconds: int = 300,
    ) -> DealBriefPlan:
        """Evaluate a DealPacket deterministically and return an unsigned DealBriefPlan."""
        metrics = compute_underwriting_metrics(packet, self._thresholds)
        actions: list[DealAction] = []

        if not metrics.passes_cap_rate or not metrics.passes_cash_on_cash:
            actions.append(
                DealAction(
                    action_type="REJECT_UNDERWRITING_MATH",
                    risk_score=3,
                    rationale=(
                        f"Investment underwriting failed thresholds: "
                        f"cap_rate={metrics.cap_rate:.4f}, "
                        f"cash_on_cash={metrics.cash_on_cash_return:.4f}."
                    ),
                    citations=["underwriting.cap_rate", "underwriting.cash_on_cash"],
                    mitigations=[
                        "Renegotiate purchase price to meet minimum Cap Rate and CoC targets"
                    ],
                    rollback_steps=synthesize_rollback_steps("REJECT_UNDERWRITING_MATH"),
                )
            )

        actions.extend(
            detect_disclosure_contradictions(
                packet, max_roof_delta=self._thresholds.max_roof_age_delta_years
            )
        )
        actions.extend(
            evaluate_flood_zone_risk(packet, high_risk_zones=self._thresholds.high_risk_fema_zones)
        )

        if not actions:
            actions.append(
                DealAction(
                    action_type="APPROVE_DEAL_BRIEF",
                    risk_score=1,
                    rationale="All deterministic underwriting, disclosure, and FEMA checks passed.",
                    citations=["underwriting.passed", "disclosure.clean", "fema.clear"],
                    mitigations=["Standard closing checklist"],
                    rollback_steps=synthesize_rollback_steps("APPROVE_DEAL_BRIEF"),
                )
            )

        now = datetime.now(UTC)
        return DealBriefPlan(
            plan_id=plan_id or f"plan-{uuid4().hex}",
            deal_id=packet.deal_id,
            issued_at=now,
            expires_at=now + timedelta(seconds=ttl_seconds),
            engine_tier="deterministic",
            underwriting_metrics=metrics,
            actions=actions,
        )
