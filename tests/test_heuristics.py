"""Unit tests for Phase 4 deterministic underwriting, contradictions, and FEMA rules."""

from __future__ import annotations

from pathlib import Path

import pytest

from real_estate_deal_desk_mcp.config import CatalogNotFoundError
from real_estate_deal_desk_mcp.heuristics import (
    DeterministicHeuristicsEngine,
    UnderwritingThresholds,
    compute_underwriting_metrics,
    detect_disclosure_contradictions,
    evaluate_flood_zone_risk,
    load_underwriting_thresholds,
)
from real_estate_deal_desk_mcp.models.deal_packet import (
    DealPacket,
    HOABylaws,
    HomeInspection,
    SellerDisclosure,
)


def _base_packet() -> DealPacket:
    return DealPacket(
        deal_id="deal-401",
        property_address="100 Congress Ave, Austin, TX",
        purchase_price=400_000.0,
        noi=28_000.0,  # 7.0% cap rate
        annual_pre_tax_cash_flow=9_000.0,  # 9.0% CoC
        total_cash_invested=100_000.0,
        monthly_piti=2_100.0,
        monthly_hoa=150.0,
        fema_flood_zone="X",
        deal_type="investment",
    )


def test_load_underwriting_thresholds_from_repo_catalog() -> None:
    """Verify config/underwriting_thresholds.json loads exact Phase 4 thresholds."""
    catalog_path = Path("config/underwriting_thresholds.json")
    thresholds = load_underwriting_thresholds(catalog_path)
    assert thresholds.min_cap_rate_pct == 5.5
    assert thresholds.min_cash_on_cash_pct == 7.0
    assert thresholds.max_roof_age_delta_years == 3
    assert thresholds.high_risk_fema_zones == ("AE", "VE")
    assert thresholds.min_cap_rate == pytest.approx(0.055)
    assert thresholds.min_cash_on_cash == pytest.approx(0.070)


def test_catalog_not_found_and_corrupted_routes_to_fallback(tmp_path: Path) -> None:
    """Missing, corrupted, or invalid catalog raises CatalogNotFoundError and falls back."""
    missing = tmp_path / "missing.json"
    with pytest.raises(CatalogNotFoundError):
        load_underwriting_thresholds(missing)

    corrupted = tmp_path / "corrupted.json"
    corrupted.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(CatalogNotFoundError):
        load_underwriting_thresholds(corrupted)

    invalid_schema = tmp_path / "invalid_schema.json"
    invalid_schema.write_text('{"min_cap_rate_pct": 5.5, "unknown_key": 1}', encoding="utf-8")
    with pytest.raises(CatalogNotFoundError):
        load_underwriting_thresholds(invalid_schema)

    engine = DeterministicHeuristicsEngine(catalog_path=missing)
    assert engine.used_fallback_thresholds is True
    assert engine.thresholds == UnderwritingThresholds()
    assert engine.thresholds.min_cap_rate_pct == 5.5
    assert engine.thresholds.min_cash_on_cash_pct == 7.0


def test_underwriting_math_and_investment_walkaway_rules() -> None:
    """Verify Cap Rate, CoC, PITI+HOA math, and REJECT_UNDERWRITING_MATH."""
    passing = _base_packet()
    metrics = compute_underwriting_metrics(passing)
    assert metrics.cap_rate == pytest.approx(0.07)
    assert metrics.cash_on_cash_return == pytest.approx(0.09)
    assert metrics.monthly_carrying_cost == pytest.approx(2250.0)
    assert metrics.passes_cap_rate is True
    assert metrics.passes_cash_on_cash is True

    engine = DeterministicHeuristicsEngine()
    approved = engine.evaluate(passing, plan_id="plan-pass")
    assert approved.actions[0].action_type == "APPROVE_DEAL_BRIEF"
    assert approved.actions[0].risk_score == 1

    low_cap = passing.model_copy(update={"noi": 20_000.0})  # 5.0% < 5.5%
    low_cap_plan = engine.evaluate(low_cap, plan_id="plan-low-cap")
    assert low_cap_plan.actions[0].action_type == "REJECT_UNDERWRITING_MATH"
    assert low_cap_plan.actions[0].risk_score == 3
    assert low_cap_plan.underwriting_metrics.passes_cap_rate is False

    low_coc = passing.model_copy(update={"annual_pre_tax_cash_flow": 6_000.0})  # 6.0% < 7.0%
    low_coc_plan = engine.evaluate(low_coc, plan_id="plan-low-coc")
    assert low_coc_plan.actions[0].action_type == "REJECT_UNDERWRITING_MATH"
    assert low_coc_plan.underwriting_metrics.passes_cash_on_cash is False

    primary = low_cap.model_copy(
        update={"deal_type": "primary_residence", "annual_pre_tax_cash_flow": 0.0}
    )
    primary_metrics = compute_underwriting_metrics(primary)
    assert primary_metrics.passes_cap_rate is True
    assert primary_metrics.passes_cash_on_cash is True


@pytest.mark.parametrize(
    "packet_patch",
    [
        {
            "seller_disclosure": SellerDisclosure(water_intrusion_reported=False),
            "home_inspection": HomeInspection(water_intrusion_found=True),
        },
        {
            "seller_disclosure": SellerDisclosure(foundation_defects_reported=False),
            "home_inspection": HomeInspection(foundation_defects_found=True),
        },
        {
            "seller_disclosure": SellerDisclosure(roof_age_years=5.0),
            "home_inspection": HomeInspection(estimated_roof_age_years=9.5),
        },
        {
            "seller_disclosure": SellerDisclosure(unpermitted_work_reported=False),
            "home_inspection": HomeInspection(unpermitted_work_found=True),
        },
        {
            "hoa_bylaws": HOABylaws(short_term_rental_ban=True),
        },
    ],
)
def test_contradiction_rules_flag_risk_score_4(packet_patch: dict[str, object]) -> None:
    """Verify all 5 contradiction vectors trigger FLAG_DISCLOSURE_CONTRADICTION (risk 4)."""
    packet = _base_packet().model_copy(update=packet_patch)
    actions = detect_disclosure_contradictions(packet)
    assert len(actions) == 1
    assert actions[0].action_type == "FLAG_DISCLOSURE_CONTRADICTION"
    assert actions[0].risk_score == 4
    assert actions[0].rollback_steps


def test_roof_delta_at_boundary_does_not_flag() -> None:
    """Roof age delta of exactly 3.0 years does not exceed > 3 year threshold."""
    packet = _base_packet().model_copy(
        update={
            "seller_disclosure": SellerDisclosure(roof_age_years=5.0),
            "home_inspection": HomeInspection(estimated_roof_age_years=8.0),
        }
    )
    assert detect_disclosure_contradictions(packet) == []


def test_fema_flood_zones_and_nfkc_homoglyph_normalization() -> None:
    """Verify FEMA AE/VE detection and Unicode NFKC + non-breaking space normalization."""
    zone_ae = _base_packet().model_copy(update={"fema_flood_zone": "AE"})
    ae_actions = evaluate_flood_zone_risk(zone_ae)
    assert len(ae_actions) == 1
    assert ae_actions[0].action_type == "ESCALATE_FLOOD_ZONE_RISK"
    assert ae_actions[0].risk_score == 4

    zone_ve = _base_packet().model_copy(update={"fema_flood_zone": "VE"})
    assert evaluate_flood_zone_risk(zone_ve)[0].action_type == "ESCALATE_FLOOD_ZONE_RISK"

    homoglyph_payload = _base_packet().model_dump()
    homoglyph_payload["deal_id"] = "\u00a0\uff24\uff25\uff21\uff2c\uff0d\uff14\uff10\uff12\u00a0"
    homoglyph_payload["fema_flood_zone"] = "\u00a0\uff41\uff45\u00a0"
    homoglyph_ae = DealPacket.model_validate(homoglyph_payload)
    assert homoglyph_ae.deal_id == "deal-402"
    assert homoglyph_ae.fema_flood_zone == "AE"
    assert evaluate_flood_zone_risk(homoglyph_ae)[0].action_type == "ESCALATE_FLOOD_ZONE_RISK"

    unvalidated_homoglyph = _base_packet().model_copy(
        update={"fema_flood_zone": "\u00a0\uff41\uff45\u00a0"}
    )
    assert (
        evaluate_flood_zone_risk(unvalidated_homoglyph)[0].action_type == "ESCALATE_FLOOD_ZONE_RISK"
    )

    zone_x = _base_packet().model_copy(update={"fema_flood_zone": "X"})
    assert evaluate_flood_zone_risk(zone_x) == []
