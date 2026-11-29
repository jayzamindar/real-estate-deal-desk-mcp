"""FEMA flood zone geo-compliance rules."""

from __future__ import annotations

from collections.abc import Iterable

from real_estate_deal_desk_mcp.guardrails.rollback import synthesize_rollback_steps
from real_estate_deal_desk_mcp.models.deal_packet import DealPacket
from real_estate_deal_desk_mcp.models.enums import normalize_identifier
from real_estate_deal_desk_mcp.models.remediation import DealAction

HIGH_RISK_FLOOD_ZONES: frozenset[str] = frozenset({"AE", "VE"})


def evaluate_flood_zone_risk(
    packet: DealPacket,
    high_risk_zones: Iterable[str] | None = None,
) -> list[DealAction]:
    """Flag FEMA Flood Zones AE or VE with Risk Score 4 escalation."""
    zone = normalize_identifier(packet.fema_flood_zone).upper()
    allowed_high_risk = (
        frozenset(normalize_identifier(z).upper() for z in high_risk_zones)
        if high_risk_zones is not None
        else HIGH_RISK_FLOOD_ZONES
    )
    if zone not in allowed_high_risk:
        return []

    return [
        DealAction(
            action_type="ESCALATE_FLOOD_ZONE_RISK",
            risk_score=4,
            rationale=f"Property lies in high-risk FEMA Special Flood Hazard Area Zone {zone}.",
            citations=[f"fema_flood_zone:{zone}"],
            mitigations=[
                "Verify mandatory NFIP flood insurance binder",
                "Require elevation certificate prior to underwriting sign-off",
            ],
            rollback_steps=synthesize_rollback_steps("ESCALATE_FLOOD_ZONE_RISK"),
        )
    ]
