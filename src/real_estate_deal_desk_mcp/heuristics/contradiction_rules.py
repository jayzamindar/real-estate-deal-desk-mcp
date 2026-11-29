"""Cross-document contradiction rules between Seller Disclosures, Inspections, and HOA."""

from __future__ import annotations

from real_estate_deal_desk_mcp.guardrails.rollback import synthesize_rollback_steps
from real_estate_deal_desk_mcp.models.deal_packet import DealPacket
from real_estate_deal_desk_mcp.models.enums import normalize_identifier
from real_estate_deal_desk_mcp.models.remediation import DealAction

ROOF_AGE_DELTA_THRESHOLD_YEARS = 3.0


def detect_disclosure_contradictions(
    packet: DealPacket,
    max_roof_delta: float = ROOF_AGE_DELTA_THRESHOLD_YEARS,
) -> list[DealAction]:
    """Detect mismatches across seller disclosure, home inspection, and HOA bylaws."""
    findings: list[str] = []
    citations: list[str] = []

    sd = packet.seller_disclosure
    hi = packet.home_inspection
    hoa = packet.hoa_bylaws

    if not sd.water_intrusion_reported and hi.water_intrusion_found:
        findings.append("Seller disclosure omitted water intrusion found in home inspection.")
        citations.extend(["seller_disclosure.water_intrusion", "home_inspection.water_intrusion"])

    if not sd.foundation_defects_reported and hi.foundation_defects_found:
        findings.append("Seller disclosure omitted foundation defects found in home inspection.")
        citations.extend(
            ["seller_disclosure.foundation_defects", "home_inspection.foundation_defects"]
        )

    roof_delta = abs(hi.estimated_roof_age_years - sd.roof_age_years)
    if roof_delta > max_roof_delta:
        findings.append(
            f"Roof age delta ({roof_delta:.1f} yrs) exceeds {max_roof_delta:.1f} yr threshold."
        )
        citations.extend(["seller_disclosure.roof_age", "home_inspection.estimated_roof_age"])

    if not sd.unpermitted_work_reported and hi.unpermitted_work_found:
        findings.append("Unpermitted work detected in inspection but omitted in disclosure.")
        citations.extend(["seller_disclosure.unpermitted_work", "home_inspection.unpermitted_work"])

    if normalize_identifier(packet.deal_type) == "investment" and (
        hoa.rental_ban or hoa.short_term_rental_ban
    ):
        findings.append("HOA bylaws prohibit rental/short-term rental for an investment deal.")
        citations.append("hoa_bylaws.rental_restrictions")

    if not findings:
        return []

    return [
        DealAction(
            action_type="FLAG_DISCLOSURE_CONTRADICTION",
            risk_score=4,
            rationale=" ".join(findings),
            citations=citations,
            mitigations=[
                "Issue formal disclosure cure request to seller",
                "Require licensed specialist re-inspection before closing",
            ],
            rollback_steps=synthesize_rollback_steps("FLAG_DISCLOSURE_CONTRADICTION"),
        )
    ]
