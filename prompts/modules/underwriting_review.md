# Module: Deterministic Underwriting Review

Verify the financial metrics of the `DealPacket`:

1. **Cap Rate:** `NOI / purchase_price`
   - Investment threshold: must be `>= 0.055` (`5.5%`).
2. **Cash-on-Cash Return:** `annual_pre_tax_cash_flow / total_cash_invested`
   - Investment threshold: must be `>= 0.070` (`7.0%`).
3. **Monthly Carrying Cost:** `monthly_piti + monthly_hoa`.

Decision Rules:
- For `deal_type="investment"`, if Cap Rate `< 0.055` or Cash-on-Cash `< 0.070`, emit `action_type="REJECT_UNDERWRITING_MATH"` with `risk_score=3`, citing the exact computed ratios, plus `mitigations` and `rollback_steps`.
- If underwriting, disclosures, HOA bylaws, and FEMA flood zone all pass cleanly, emit `action_type="APPROVE_DEAL_BRIEF"` with `risk_score=1`.
