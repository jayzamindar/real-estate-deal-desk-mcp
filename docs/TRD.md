# Technical Requirements Document (`docs/TRD.md`)

**Project:** Real Estate Deal Desk MCP (`real-estate-deal-desk-mcp`)  
**Version:** 1.0.0  
**Status:** Approved Baseline Specification  
**Runtime:** Python 3.13+ | FastAPI + Starlette SSE + `stdio` JSON-RPC 2.0

---

## 1. Architectural Trade-Offs & Persistence Strategy

### 1.1 Hybrid RAG: PostgreSQL 16 + `pgvector` vs. Standalone Vector Stores
`real-estate-deal-desk-mcp` selects **PostgreSQL 16 + `pgvector`** over standalone vector databases (Pinecone, Chroma, standalone FAISS) for three institutional reasons:
1. **Atomic Hybrid Filtering (SQL + Cosine + `tsvector` RRF):** Real estate deal audits require exact metadata filtering (`deal_id`, `doc_type IN ('seller_disclosure', 'home_inspection', 'hoa_bylaws', 'property_comps')`, `effective_date`) combined with semantic cosine similarity (`vector(768)` / `HNSW`) and exact lexical keyword matching (`tsvector` GIN index for legal clauses like `"short-term rental"`, `"Zone AE"`, `"foundation"`), fused via Reciprocal Rank Fusion (RRF).
2. **Transactional Integrity & Multi-Cloud Portability:** Managed PostgreSQL 16 is natively available on AWS RDS/Aurora, Azure Database for PostgreSQL, and Google Cloud SQL without vendor-locked proprietary APIs.
3. **Zero-Cost Local & CI/CD Parity:** Runs identically in local Docker Compose and cloud environments.

### 1.2 Audit Ledger: SQLite WAL (`data/real_ledger.db`) with MVCC Read-Bypass
All audit events, idempotency keys, and signed deal brief records are persisted to **SQLite in WAL mode (`PRAGMA journal_mode=WAL;`)** alongside daily rotated JSONL files (`audit_logs/audit-YYYY-MM-DD.jsonl`):
- **Write-Only `FileLock` Isolation:** Cross-platform `filelock.FileLock(..., timeout=FILELOCK_TIMEOUT_SEC)` (default `10.0s`) is instantiated **per-operation** inside write methods (`INSERT`, `UPDATE`, `DELETE`, `PRAGMA wal_checkpoint`) and offloaded from FastAPI async routes via `asyncio.to_thread()`. Sharing a single `FileLock` across threads is forbidden to prevent Windows file-descriptor contention.
- **MVCC Read-Bypass:** All `SELECT` queries completely bypass `filelock` and use SQLite native MVCC, eliminating reader/writer starvation.
- **Busy Timeout & Checkpointing:** Every connection sets `PRAGMA busy_timeout = 5000;` and closes inside `try...finally`. Periodic `PRAGMA wal_checkpoint(PASSIVE);` and shutdown/50MB-threshold `PRAGMA wal_checkpoint(TRUNCATE);` prevent `*.db-wal` bloat.
- **Schema Versioning:** Startup checks `PRAGMA user_version` and executes idempotent version-incrementing migrations in dedicated write transactions.
- **JSONL Retention:** Daily rotation (`audit-YYYY-MM-DD.jsonl`), 50MB per-file cap, 30-day retention (`AUDIT_LOG_MAX_RETENTION_DAYS=30`), and 500MB cumulative cap (`AUDIT_LOG_MAX_SIZE_MB=500`).

---

## 2. Canonical Pydantic v2 Data Contracts

All domain models enforce `model_config = ConfigDict(extra="forbid", frozen=True)` and Unicode NFKC normalization (`unicodedata.normalize("NFKC", val).strip().casefold()`) on identifiers and principal names.

### 2.1 Canonical `ActionType` Enum
```python
ActionType = Literal[
    "APPROVE_DEAL_BRIEF",
    "FLAG_DISCLOSURE_CONTRADICTION",
    "ESCALATE_FLOOD_ZONE_RISK",
    "REJECT_UNDERWRITING_MATH",
    "QUARANTINE_FOR_BROKER_REVIEW",
]
```
Any action outside this allowlist triggers fail-closed quarantine: `quarantined=True`, `quarantine_reason="INVALID_ACTION_ENUM_TYPE"`.

### 2.2 Core Contracts (`src/real_estate_deal_desk_mcp/models/`)
- **`DealPacket` (`deal_packet.py`):** `deal_id`, `property_address`, `purchase_price`, `noi`, `annual_pre_tax_cash_flow`, `total_cash_invested`, `monthly_piti`, `monthly_hoa`, `fema_flood_zone`, `deal_type` (`"investment" | "primary_residence"`), `seller_disclosure`, `home_inspection`, `hoa_bylaws`, `rent_roll`, `property_comps`.
- **`DealAction` (`remediation.py`):** `action_type: ActionType`, `risk_score: int` (`1..5`), `rationale: str`, `citations: list[str]`, `mitigations: list[str]`, `rollback_steps: list[str]`, `quarantined: bool`, `quarantine_reason: str | None`.
- **`DealBriefPlan` (`remediation.py`):** `plan_id: str` (monotonic nonce / idempotency key), `deal_id: str`, `issued_at: datetime` (ISO-8601 UTC), `expires_at: datetime` (TTL $\le 300\text{s}$), `engine_tier: Literal["gemini", "openrouter", "deterministic"]`, `underwriting_metrics: UnderwritingMetrics`, `actions: list[DealAction]`, `execution_payload: dict[str, Any]` (excluded from LLM `responseSchema`, populated deterministically by `GuardrailEngine`), `plan_digest: str`, `plan_signature: str`.
- **`AuditLedgerEntry` (`audit.py`):** `event_id`, `plan_id`, `deal_id`, `event_type`, `action_type`, `risk_score`, `quarantined`, `engine_tier`, `timestamp_utc`.

---

## 3. Deterministic Underwriting & Heuristics Formulas

1. **Cap Rate:**
   $$\text{Cap Rate} = \frac{\text{Net Operating Income (NOI)}}{\text{Purchase Price}}$$
   - Investment deal walk-away rule: $\text{Cap Rate} < 0.055$ ($5.5\%$) $\rightarrow$ `REJECT_UNDERWRITING_MATH`.
2. **Cash-on-Cash Return:**
   $$\text{Cash-on-Cash Return} = \frac{\text{Annual Pre-Tax Cash Flow}}{\text{Total Cash Invested}}$$
   - Investment deal walk-away rule: $\text{CoC} < 0.070$ ($7.0\%$) $\rightarrow$ `REJECT_UNDERWRITING_MATH`.
3. **Monthly Carrying Cost:**
   $$\text{Monthly PITI + HOA} = \text{Principal} + \text{Interest} + \text{Taxes} + \text{Insurance} + \text{HOA}$$
4. **Catalog Lookup:** Thresholds load from `config/underwriting_thresholds.json`. Missing/corrupted catalog raises `CatalogNotFoundError` and routes to Tertiary offline heuristics.

---

## 4. AI Reasoning, `responseSchema` Sanitization & Fallback Cascade

1. **Primary (Gemini 3.8 Flash High):**
   - Model ID loaded dynamically from `GEMINI_MODEL_NAME` (default `gemini-3.8-flash-high`).
   - `generationConfig.thinkingConfig.thinkingBudget = 2048` (configurable via `GEMINI_THINKING_BUDGET`).
   - `generationConfig.maxOutputTokens = 8192` (hard cap).
   - Exponential backoff with full jitter: 3 attempts (base `1.0s`, max `8.0s`) on HTTP 429/503.
   - Untrusted deal text wrapped in `<untrusted_telemetry_data>...</untrusted_telemetry_data>`.
2. **OpenAPI 3.0 `responseSchema` Sanitizer (`clean_gemini_schema()`):**
   - Dereference and inline all `$defs` and `$ref` pointers.
   - Collapse Pydantic v2 `{"anyOf": [{"type": "..."}, {"type": "null"}]}` into `{"type": "...", "nullable": True}`.
   - Filter keys strictly via `ALLOWED_GEMINI_FIELDS = {"type", "description", "nullable", "enum", "properties", "items", "required", "title"}`.
   - Re-inject `{"type": "object"}` for dynamic object scopes and **exclude `execution_payload`** from LLM `responseSchema`.
3. **Secondary (OpenRouter Fallback):**
   - Triggered on any Primary exception (`httpx.TimeoutException`, `httpx.HTTPStatusError`, `json.JSONDecodeError`, `pydantic.ValidationError`, Protobuf errors, empty output, or RAM watchdog $\ge 1750\text{ MB}$).
   - Strips `<think>...</think>` reasoning blocks and markdown code fences before JSON decoding.
4. **Tertiary (Deterministic Offline Heuristics):**
   - Triggered on Secondary failure, `CatalogNotFoundError`, or cost/token circuit breaker breach (`MAX_SESSION_TOKEN_BUDGET=500_000`, `DAILY_API_COST_LIMIT_USD=10.00`).

---

## 5. Cryptographic Signing, Anti-Replay & Transport Security

### 5.1 Canonical HMAC-SHA256 Signing
- **Canonical Payload:**
  ```python
  canonical = json.dumps(
      plan.model_dump(mode="json", exclude={"plan_digest", "plan_signature"}),
      sort_keys=True,
      separators=(",", ":"),
      ensure_ascii=False,
  )
  ```
- **Digest & Signature:** `plan_digest = sha256(canonical.encode("utf-8")).hexdigest()`; `plan_signature = hmac.new(secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()`.
- **Verification:** Constant-time `hmac.compare_digest()`. Reject if `current_time >= expires_at` (strict $\le 300\text{s}$ TTL) or if `plan_id` / `idempotency_key` is replayed (cached plan returned for valid idempotent retries within TTL).
- **Fail-Closed Secrets:** Startup raises `RuntimeError` if `ENVIRONMENT=production` and `PLAN_SIGNING_SECRET` or `REAL_ESTATE_DEAL_DESK_MCP_WEBHOOK_SECRET` is unset or default.

### 5.2 Dual-Layer 10MB Ceiling & Auth
- **Max Body Size:** `10485760` bytes (10MB).
  1. Fast-path `Content-Length > 10485760` $\rightarrow$ HTTP 413 / JSON-RPC `-32600`.
  2. Streaming chunk byte counter for `Transfer-Encoding: chunked` $\rightarrow$ aborts with HTTP 413 before heap buffering.
- **SSE Auth:** `Authorization: Bearer <key>`, `X-API-Key: <key>`, or `?apiKey=<key>` compared via `hmac.compare_digest()`. `SensitiveQueryParamFilter` redacts `apiKey=***` in `uvicorn.access`. Fail-closed HTTP 401 when `ENVIRONMENT=production` or `REQUIRE_AUTH=true` and `MCP_API_KEY` is unset.

---

## 6. JSON-RPC 2.0 MCP Contracts

- **Protocol Version:** `"2024-11-05"` negotiated in `initialize` response.
- **HTTP/SSE Endpoints:** `/v1/sse`, `/v1/messages`, `/v1/health` (plus root `/sse`, `/messages`, `/health` aliases). Graceful `SIGTERM`/`SIGINT` drainage + `PRAGMA wal_checkpoint(TRUNCATE);`.
- **MCP Tools:**
  1. `ingest_deal_packet(deal_packet: DealPacket) -> IngestionResult`
  2. `audit_property_deal(deal_id: str, dry_run: bool = False) -> DealBriefPlan`
  3. `generate_deal_brief(deal_id: str, idempotency_key: str, dry_run: bool = False) -> DealBriefPlan`
  4. `get_deal_audit_summary() -> AuditSummary`
- **MCP Prompts (`prompts/list`, `prompts/get`):** `deal_audit_runbook`, `broker_escalation_procedure`.
- **MCP Resources (`resources/list`, `resources/read`):** `dealdesk://audit/ledger`, `dealdesk://policies/risk-matrix`, `dealdesk://config/underwriting-thresholds`, `dealdesk://runbooks/deal-audit`.

---

## 7. Non-Functional Requirements (NFRs)

| Category | Requirement |
|---|---|
| **Memory & Image** | Hard container ceiling `2048MB` RAM (watchdog drop at `1750MB`); non-root `sentinel:sentinel` (UID `10001`); Docker image $< 75\text{ MB}$. |
| **Encoding** | Explicit `encoding="utf-8"` on 100% of file I/O and subprocess decoders; raw-byte newline buffering on `stdio`. |
| **Observability** | OpenTelemetry `TracerProvider` & `MeterProvider` spans with `.shutdown()` on teardown; Four Golden Signals alerting. |
| **Test Gate** | `pytest-timeout` (`timeout=15`, `timeout_method="thread"`), $\ge 90\%$ coverage, `ruff`, `mypy` strict. |
