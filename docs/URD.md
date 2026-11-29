# User Requirements Document (`docs/URD.md`)

**Project:** Real Estate Deal Desk MCP (`real-estate-deal-desk-mcp`)  
**Version:** 1.0.0  
**Status:** Approved Baseline Specification  
**Target Runtime:** Python 3.13+ | Dual-Transport MCP (`stdio` JSON-RPC 2.0 & FastAPI/Starlette SSE)

---

## 1. Executive Purpose

`real-estate-deal-desk-mcp` is an enterprise Model Context Protocol (MCP) server and deterministic underwriting/compliance engine for residential and commercial real estate brokerages, investment syndicates, and transaction desks. It ingests unstructured deal packets (Seller Disclosures, Home Inspections, HOA Bylaws, Rent Rolls, and Property Comps), detects cross-document contradictions, verifies FEMA flood zone compliance, computes deterministic investment underwriting math, and enforces Human-in-the-Loop (HITL) broker approval gates with PII-masked, HMAC-SHA256-signed CRM payloads.

---

## 2. Core User Personas

### Persona 1: Residential / Commercial Transaction Coordinator (TC)
- **Role & Context:** Manages 15–40 active escrows simultaneously. Receives messy, multi-part PDF deal packets via email or transaction portals containing scanned Seller Disclosures, 60-page Home Inspection reports, HOA CC&Rs/Bylaws, and Rent Rolls.
- **Pain Points:** Manual cross-checking between seller claims ("no known roof leaks or foundation issues") and inspector findings takes 2–4 hours per deal and is error-prone under closing deadlines.
- **Primary Goals:**
  - Upload or stream a deal packet (`ingest_deal_packet`) and receive structured, citation-grounded contradiction flags within seconds.
  - Ensure all client PII (SSNs, bank account numbers, routing numbers, personal phone/email) is automatically masked before any CRM sync or escalation notice is generated.
  - Trigger fast local audits via desktop MCP clients (`stdio`) or shared brokerage portals (`/v1/sse`).

### Persona 2: Investment Underwriting Analyst
- **Role & Context:** Evaluates residential multi-family, build-to-rent, and commercial acquisition targets for institutional and private-equity buyers.
- **Pain Points:** LLM-generated spreadsheets frequently hallucinate Cap Rate, Cash-on-Cash Return, or PITI + HOA debt-service calculations, creating fiduciary and financial risk.
- **Primary Goals:**
  - Enforce 100% deterministic Python underwriting math (`audit_property_deal`) with zero LLM arithmetic synthesis.
  - Automatically trigger walk-away flags (`REJECT_UNDERWRITING_MATH`) when investment deals fall below institutional thresholds (`Cap Rate < 5.5%` or `Cash-on-Cash Return < 7.0%`).
  - Access hybrid semantic + SQL search over Property Comps and Rent Rolls backed by PostgreSQL 16 + `pgvector`.

### Persona 3: Managing Broker (HITL Approver)
- **Role & Context:** Holds legal and fiduciary sign-off authority for the brokerage. Reviews escalated high-risk deals before CRM stage advancement or client transmission.
- **Pain Points:** High-risk deals (FEMA Flood Zones `AE`/`VE`, undisclosed water/foundation defects, HOA short-term rental bans) can slip into CRM automation without explicit broker sign-off or rollback plans.
- **Primary Goals:**
  - Review quarantined actions (`QUARANTINE_FOR_BROKER_REVIEW`, `ESCALATE_FLOOD_ZONE_RISK`, `FLAG_DISCLOSURE_CONTRADICTION`) with exact page/section citations and deterministic rollback procedures.
  - Verify cryptographic tamper-evidence (HMAC-SHA256 `plan_signature` with $\le 300\text{s}$ anti-replay TTL) before authorizing downstream CRM updates (`generate_deal_brief`).
  - Inspect immutable audit trails (`get_deal_audit_summary` and `dealdesk://audit/ledger`) across all brokerage deals.

---

## 3. End-to-End User Workflows

### Workflow A: Messy PDF Deal Packet Upload & Hybrid RAG Ingestion
1. **Initiation:** The Transaction Coordinator invokes `ingest_deal_packet` via `stdio` (local Claude/IDE MCP client) or authenticated HTTPS `/v1/sse` (remote brokerage gateway).
2. **Ingress Defense:** The transport layer enforces a strict **10MB (10,485,760 bytes)** streaming payload ceiling (rejecting breaches with HTTP 413 / JSON-RPC `-32600`) and validates `MCP_API_KEY` in constant time (`hmac.compare_digest`).
3. **Normalization & PII Scrubbing:** Property identifiers and entity names undergo Unicode NFKC normalization (`unicodedata.normalize("NFKC", val).strip().casefold()`). Sensitive PII patterns (SSNs, bank account numbers) are redacted before indexing or prompt compilation.
4. **Chunking & Indexing:** Documents (Seller Disclosures, Home Inspections, HOA Bylaws, Rent Rolls, Property Comps) are chunked under bounded token limits ($< 4,000$ tokens/batch) and stored in PostgreSQL 16 + `pgvector` with `tsvector` full-text indices and metadata tags (`deal_id`, `doc_type`, `page_number`).

### Workflow B: Automated Contradiction Flagging & FEMA Flood Zone Verification
1. **Audit Invocation:** The Coordinator or Analyst invokes `audit_property_deal` for a given `deal_id` (optionally with `--dry-run` for simulation).
2. **Hybrid Retrieval & Heuristics:** The engine retrieves relevant clauses via PostgreSQL `pgvector` Reciprocal Rank Fusion (RRF) and runs deterministic rule modules:
   - **Cross-Document Contradiction (`contradiction_rules.py`):** Compares Seller Disclosures against Home Inspections and HOA Bylaws. Flags `FLAG_DISCLOSURE_CONTRADICTION` (Risk Score 4) on roof age deltas $> 3$ years, undisclosed water intrusion, foundation defects, unpermitted work, or HOA short-term rental bans.
   - **Geo/FEMA Compliance (`geo_compliance.py`):** Evaluates FEMA Flood Zone designations. Flags `ESCALATE_FLOOD_ZONE_RISK` (Risk Score 4) for High-Risk Special Flood Hazard Areas `AE` or `VE`.
3. **Resilient 3-Tier Reasoning Cascade:**
   - **Tier 1 (Primary):** Gemini 3.8 Flash High (`thinkingBudget=2048`, `maxOutputTokens=8192`) with sanitized OpenAPI 3.0 `responseSchema` and `<untrusted_telemetry_data>` prompt isolation.
   - **Tier 2 (Secondary):** OpenRouter/OpenAI-compatible fallback (e.g., Qwen 2.5 Coder 32B) with `<think>` block stripping on any Tier 1 timeout, HTTP 429/503, validation error, or RAM watchdog trigger ($1750\text{ MB}$).
   - **Tier 3 (Tertiary):** Offline Deterministic Real Estate Underwriting & Contradiction Heuristics Engine guaranteeing 100% evaluation uptime during API outages or cost-circuit-breaker trips (`MAX_SESSION_TOKEN_BUDGET=500_000`, `DAILY_API_COST_LIMIT_USD=10.00`).

### Workflow C: Deterministic Financial Underwriting
1. **Catalog Lookup:** The Underwriting Engine loads regional thresholds from `config/underwriting_thresholds.json`. If missing or corrupted, it raises `CatalogNotFoundError` and routes to Tertiary offline heuristics without silent defaults.
2. **Exact Formula Execution:** Computes Cap Rate ($\text{NOI} / \text{Purchase Price}$), Cash-on-Cash Return ($\text{Annual Pre-Tax Cash Flow} / \text{Total Cash Invested}$), and Monthly PITI + HOA in pure Python.
3. **Walk-Away Gate:** If `Cap Rate < 5.5%` or `Cash-on-Cash Return < 7.0%` on an investment deal, the engine deterministically proposes `REJECT_UNDERWRITING_MATH`.

### Workflow D: Human-in-the-Loop (HITL) Quarantine & HMAC-Signed CRM Approval Gate
1. **Guardrail & Action Validation:** `GuardrailEngine` validates the proposed action against the canonical `ActionType` Enum (`APPROVE_DEAL_BRIEF`, `FLAG_DISCLOSURE_CONTRADICTION`, `ESCALATE_FLOOD_ZONE_RISK`, `REJECT_UNDERWRITING_MATH`, `QUARANTINE_FOR_BROKER_REVIEW`). Any unknown verb is immediately quarantined (`INVALID_ACTION_ENUM_TYPE`).
2. **Deterministic Overwriting:** `GuardrailEngine` unconditionally overwrites `execution_payload["crm_sync_payload"]`, `execution_payload["broker_escalation_notice"]`, and `execution_payload["rollback"]` using PII-masked Python templates—discarding any LLM-generated payload text.
3. **Quarantine Enforcement:** Any action with Safety Risk Score $\ge 3$ lacking explicit validated mitigations and deterministic rollback steps is marked `quarantined=True` (`MISSING_MANDATORY_ROLLBACK`) and routed to the Managing Broker.
4. **Cryptographic Sealing & Ledger Persistence:** `generate_deal_brief` seals the plan with a canonical JSON SHA-256 `plan_digest` and HMAC-SHA256 `plan_signature` containing `issued_at`, `expires_at` (TTL $\le 300\text{s}$), and a monotonic `plan_id` / `idempotency_key`. The event is persisted to the SQLite WAL ledger (`data/real_ledger.db`) and daily rotated JSONL logs (`audit_logs/audit-YYYY-MM-DD.jsonl`).

---

## 4. Dual-Transport & Accessibility Requirements

| Transport Mode | Target User / Client | Endpoint / Interface | Security & Framing Controls |
|---|---|---|---|
| **Local `stdio`** | Desktop AI IDEs, Claude Desktop, local CLI analysts | `real-estate-deal-desk-mcp run-mcp --transport stdio` | Line-delimited JSON-RPC 2.0, UTF-8 byte buffering, logs to `stderr`, 10MB frame cap (`-32600`), graceful `EOFError`/`BrokenPipeError` exit. |
| **Remote `SSE`** | Brokerage web portals, multi-user Deal Desks, cloud gateways | `/v1/sse`, `/v1/messages`, `/v1/health` (plus root aliases) | Timing-safe `MCP_API_KEY` auth (`Authorization`, `X-API-Key`, `?apiKey=` redacted in logs), dual-layer 10MB HTTP 413 guard, `SIGTERM` stream drainage. |
| **Click CLI** | SREs, CI/CD pipelines, batch underwriting scripts | `real-estate-deal-desk-mcp audit --deal-packet ...` | `--dry-run` simulation flag, deterministic exit codes, structured JSON output. |
