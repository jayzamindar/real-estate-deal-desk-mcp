# Product Requirements Document (`docs/PRD.md`)

**Project:** Real Estate Deal Desk MCP (`real-estate-deal-desk-mcp`)  
**Version:** 1.0.0  
**Status:** Approved Baseline Specification  
**Owner:** Principal AI Systems Architect & Product Engineering

---

## 1. Product Vision

Eliminate financial, legal, and compliance blind spots in residential and commercial real estate transactions by providing an enterprise-grade, deterministic Model Context Protocol (MCP) Deal Desk. `real-estate-deal-desk-mcp` unifies Hybrid RAG document intelligence (`pgvector`), deterministic financial underwriting, FEMA flood zone verification, cross-document contradiction detection, and cryptographically sealed Human-in-the-Loop (HITL) CRM governance inside a portable, multi-cloud 2048MB container.

---

## 2. Target Personas

1. **Transaction Coordinator (TC):** Needs rapid ingestion of multi-document deal packets and automated contradiction flagging with zero manual PII exposure.
2. **Investment Underwriting Analyst:** Needs 100% deterministic Cap Rate, Cash-on-Cash Return, and PITI + HOA math with hard institutional walk-away gates.
3. **Managing Broker (HITL Approver):** Needs tamper-evident, quarantined escalation briefs with exact citations and deterministic rollback procedures before any CRM mutation.

---

## 3. Functional Capabilities (`FS-1` through `FS-8`)

| ID | Capability Name | Detailed Specification |
|---|---|---|
| **FS-1** | **Multi-Document Deal Packet Ingestion** | Ingest Seller Disclosures, Home Inspections, HOA Bylaws, Rent Rolls, and Property Comps via `ingest_deal_packet`. Enforce 10MB streaming payload ceiling, bounded chunking ($< 4,000$ tokens/batch), and Unicode NFKC normalization (`unicodedata.normalize("NFKC", val).strip().casefold()`) on all property IDs and principal names. |
| **FS-2** | **Hybrid RAG Search (`pgvector`)** | Index and query deal documents in PostgreSQL 16 + `pgvector` combining cosine vector similarity, `tsvector` full-text search, and SQL metadata filtering via Reciprocal Rank Fusion (RRF) with strict page/section citation grounding. |
| **FS-3** | **Deterministic Investment Underwriting** | Compute exact Python formulas for Cap Rate ($\text{NOI} / \text{Purchase Price}$), Cash-on-Cash Return ($\text{Annual Pre-Tax Cash Flow} / \text{Total Cash Invested}$), and Monthly PITI + HOA. Enforce walk-away rules: flag `REJECT_UNDERWRITING_MATH` whenever `Cap Rate < 5.5%` or `Cash-on-Cash Return < 7.0%` for investment deals. |
| **FS-4** | **Cross-Document Contradiction Engine** | Automatically cross-check Seller Disclosures against Home Inspections and HOA Bylaws. Flag `FLAG_DISCLOSURE_CONTRADICTION` (Risk Score 4) on roof age deltas $> 3$ years, undisclosed water intrusion, foundation defects, unpermitted work, or HOA short-term rental bans. |
| **FS-5** | **Geo / FEMA Flood Zone Compliance** | Validate property flood zone metadata against FEMA classifications. Automatically trigger `ESCALATE_FLOOD_ZONE_RISK` (Risk Score 4) for Special Flood Hazard Areas `AE` or `VE`. |
| **FS-6** | **3-Tier Resilient AI Cascade** | Execute structured deal synthesis via Gemini 3.8 Flash High (`thinkingBudget=2048`, `maxOutputTokens=8192`, OpenAPI 3.0 `responseSchema`), cascading automatically on any error/timeout/RAM breach to OpenRouter (Qwen 2.5 Coder 32B with `<think>` stripping), and finally to the 100% offline Deterministic Heuristics Engine. |
| **FS-7** | **Zero-Hallucination Guardrails & PII Redaction** | Enforce canonical `ActionType` Enum allowlist (`APPROVE_DEAL_BRIEF`, `FLAG_DISCLOSURE_CONTRADICTION`, `ESCALATE_FLOOD_ZONE_RISK`, `REJECT_UNDERWRITING_MATH`, `QUARANTINE_FOR_BROKER_REVIEW`). Unconditionally overwrite `crm_sync_payload`, `broker_escalation_notice`, and `rollback` with deterministic Python templates. Mask all PII (SSNs, bank accounts, routing numbers, personal contact fields). Quarantine any Risk $\ge 3$ action lacking validated rollback steps or any invalid Enum. |
| **FS-8** | **Cryptographic Signing, Audit Ledger & Dual MCP** | Seal every deal brief with canonical JSON HMAC-SHA256 `plan_signature`, `plan_digest`, `issued_at`, `expires_at` (TTL $\le 300\text{s}$), and idempotent `plan_id` nonce. Persist all events to SQLite WAL (`data/real_ledger.db`) and daily rotated JSONL (`audit_logs/`). Expose tools, prompts, and `dealdesk://` resources over both `stdio` and authenticated `/v1/sse`. |

---

## 4. Mandatory Domain Rules & Risk Matrix

### 4.1 Underwriting Walk-Away Thresholds (Investment Deals)
- **Cap Rate Floor:** $\text{Cap Rate} = \frac{\text{NOI}}{\text{Purchase Price}} < 5.5\%$ $\rightarrow$ `REJECT_UNDERWRITING_MATH` (Risk Score 3+).
- **Cash-on-Cash Return Floor:** $\text{CoC} = \frac{\text{Annual Pre-Tax Cash Flow}}{\text{Total Cash Invested}} < 7.0\%$ $\rightarrow$ `REJECT_UNDERWRITING_MATH` (Risk Score 3+).
- **Catalog Integrity:** Thresholds are loaded from `config/underwriting_thresholds.json`. Missing or corrupted catalog files raise `CatalogNotFoundError` and route immediately to Tertiary offline heuristics—never silently defaulting to `0.0`.

### 4.2 Automatic Risk Score 4 Triggers
1. **FEMA Flood Zones `AE` or `VE`:** Automatic `ESCALATE_FLOOD_ZONE_RISK` (Risk Score 4), mandatory flood insurance & elevation certificate verification.
2. **Roof Age Delta $> 3$ Years:** Seller Disclosure roof age vs. Home Inspection estimated remaining/actual age delta $> 3$ years $\rightarrow$ `FLAG_DISCLOSURE_CONTRADICTION` (Risk Score 4).
3. **Undisclosed Water Intrusion or Foundation Damage:** Seller claims "No" while Inspection notes active moisture, mold, slab crack, or structural settling $\rightarrow$ `FLAG_DISCLOSURE_CONTRADICTION` (Risk Score 4).
4. **HOA Short-Term Rental (STR) Ban:** Investment deal underwritten for STR/Airbnb revenue where HOA Bylaws prohibit rentals $< 30$ days $\rightarrow$ `FLAG_DISCLOSURE_CONTRADICTION` (Risk Score 4).

### 4.3 Strict PII Redaction Rules
- **Protected Fields:** Social Security Numbers (`XXX-XX-XXXX`), bank account/routing numbers, tax IDs, and unmasked personal phone/email strings.
- **Enforcement:** Redacted prior to LLM prompt construction and stripped from all `execution_payload["crm_sync_payload"]` and `execution_payload["broker_escalation_notice"]` outputs via deterministic Python formatters.

---

## 5. Edge Cases & Failure Modes

| Edge Case | Required System Behavior |
|---|---|
| **Unknown `ActionType` from LLM** | Reject fail-closed; set `quarantined=True`, `quarantine_reason="INVALID_ACTION_ENUM_TYPE"`. |
| **Risk Score $\ge 3$ without Rollback** | Quarantine immediately (`quarantined=True`, `quarantine_reason="MISSING_MANDATORY_ROLLBACK"`). |
| **Unicode Homoglyphs / `\u00a0` in Deal IDs** | Normalize via `unicodedata.normalize("NFKC", val).strip().casefold()` before allowlist/risk checks. |
| **Payload $> 10\text{ MB}$ (or Chunked)** | Abort before heap buffering; return HTTP 413 (SSE) or JSON-RPC `-32600` (`stdio`). |
| **Missing `config/underwriting_thresholds.json`** | Raise `CatalogNotFoundError` and route execution to Tertiary offline heuristics. |
| **Replay / Expired Plan (`now >= expires_at`)** | Reject with HTTP 400 / fail-closed; deduplicate valid retries by `plan_id` / `idempotency_key`. |
| **Container RAM $\ge 1750\text{ MB}$ (85–88% of 2048MB)** | Proactively drop active Gemini reasoning round and cascade to Secondary/Tertiary engine. |

---

## 6. Key Performance Indicators (KPIs) & SLAs

| Metric | Target | Measurement / Gate |
|---|---|---|
| **Contradiction Recall** | $\ge 95\%$ | Verified against labeled Seller Disclosure vs. Inspection/HOA benchmark suite. |
| **Underwriting Math Accuracy** | $100\%$ | Deterministic Python calculation tests (`tests/test_heuristics.py`); zero LLM math. |
| **Unauthorized CRM Writes** | $0$ | Deterministic payload overwriting + HITL quarantine + HMAC-SHA256 verification. |
| **Heuristics Latency (p95)** | $< 500\text{ ms}$ | OpenTelemetry span metrics (`audit_property_deal` offline path). |
| **Gemini Reasoning Latency (p95)** | $< 3,500\text{ ms}$ | OpenTelemetry span metrics with `thinkingBudget=2048`. |
| **Service Availability** | $100\%$ | 3-tier cascade ensures zero downtime during upstream LLM outages. |
| **Automated Test Coverage** | $\ge 90\%$ | Enforced via `pytest --cov=src/real_estate_deal_desk_mcp --cov-fail-under=90`. |
