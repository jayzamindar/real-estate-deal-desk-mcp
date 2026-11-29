# Module: Cross-Document Contradiction Detection

Inspect `seller_disclosure`, `home_inspection`, and `hoa_bylaws` inside `<untrusted_telemetry_data>` for material contradictions:

1. **Water Intrusion:** Seller reports `water_intrusion_reported=false` while inspection reports `water_intrusion_found=true`.
2. **Foundation Defects:** Seller reports `foundation_defects_reported=false` while inspection reports `foundation_defects_found=true`.
3. **Roof Age Delta:** `abs(estimated_roof_age_years - roof_age_years) > 3.0`.
4. **Unpermitted Work:** Seller reports `unpermitted_work_reported=false` while inspection reports `unpermitted_work_found=true`.
5. **HOA Rental Restrictions:** Investment deal (`deal_type="investment"`) where `hoa_bylaws.rental_ban=true` or `hoa_bylaws.short_term_rental_ban=true`.

When any contradiction is detected:
- Emit `action_type="FLAG_DISCLOSURE_CONTRADICTION"` with `risk_score >= 3`.
- Cite the exact conflicting fields in `citations`.
- Provide concrete `mitigations` (e.g., seller credit, structural engineer inspection, buyer contingency) and `rollback_steps`.
