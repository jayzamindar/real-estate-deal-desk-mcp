# Module: FEMA Geo-Compliance & Broker Escalation

Evaluate `fema_flood_zone` and high-risk anomalies for broker escalation:

1. **FEMA Special Flood Hazard Areas:**
   - If `fema_flood_zone` is `"AE"` or `"VE"`, emit `action_type="ESCALATE_FLOOD_ZONE_RISK"` with `risk_score=4`.
   - Cite `fema_flood_zone`, require flood insurance quote + elevation certificate in `mitigations`, and include deterministic `rollback_steps`.
2. **Quarantine Criteria:**
   - If evidence is ambiguous, incomplete, or outside standard underwriting tolerances, emit `action_type="QUARANTINE_FOR_BROKER_REVIEW"` with `risk_score=4` and explicit `mitigations` and `rollback_steps`.
   - Never fabricate CRM escalation payloads or expose unmasked seller/buyer PII.
