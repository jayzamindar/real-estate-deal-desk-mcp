# `real-estate-deal-desk-mcp` — Principal AI Architect Interview Cheatsheet

> **Purpose:** Fast pre-interview study guide and live screen-share reference for walking through `real-estate-deal-desk-mcp` in 60 seconds and defending every architectural, security, and SRE decision.

---

## 1. 45-Second Screen-Share Opening Hook

> "Real estate deals fail when unstructured Seller Disclosures, Home Inspections, HOA Bylaws, and Rent Rolls contradict each other—or when an LLM hallucinates underwriting math and leaks seller/buyer PII into a CRM.  
>  I built `real-estate-deal-desk-mcp`: a dual-transport MCP server (`stdio` JSON-RPC 2.0 and authenticated FastAPI `/v1/sse`) that pairs Hybrid RAG (`PostgreSQL 16 + pgvector` cosine + `tsvector` RRF) with deterministic Python underwriting and FEMA flood compliance rules, a 3-tier resilient AI cascade (Gemini 3.8 Flash High → OpenRouter Qwen 2.5 Coder 32B → 100% offline heuristics), and a zero-hallucination `GuardrailEngine` that unconditionally overwrites CRM/rollback payloads with PII-masked templates, seals plans with canonical HMAC-SHA256 ($\le 300\text{s}$ TTL), and persists to SQLite WAL—all inside a non-root $\le 2048\text{ MB}$ multi-cloud container with `93.60%` test coverage."

---

## 2. Quick-Recall Module & Terminology Map (`src/real_estate_deal_desk_mcp/`)

| Module | Core Responsibility | Key Classes / Functions |
|---|---|---|
| `config.py` | Environment settings, fail-closed prod secret & auth checks | `Settings`, `CatalogNotFoundError`, `get_settings()` |
| `models/` | Immutable Pydantic v2 contracts (`extra="forbid", frozen=True`) | `ActionType`, `DealPacket`, `DealAction`, `DealBriefPlan`, `AuditLedgerEntry`, `normalize_identifier()` |
| `rag/store.py` | Hybrid semantic + lexical search with Reciprocal Rank Fusion | `HybridRAGStore`, `RAGChunk`, `RAGSearchResult`, `build_chunks_from_packet()` |
| `heuristics/` | Exact Python underwriting math, contradictions, FEMA `AE`/`VE` | `DeterministicHeuristicsEngine`, `compute_underwriting_metrics()`, `detect_disclosure_contradictions()`, `evaluate_flood_zone_risk()` |
| `reasoner/` | PromptOps, OpenAPI 3.0 sanitization, 3-tier cascade, RAM watchdog | `GeminiReasonerClient`, `OpenRouterFallbackClient`, `clean_gemini_schema()`, `wrap_untrusted_data()`, `get_process_rss_mb()` |
| `guardrails/` | Risk scoring, HITL quarantine, PII masking, payload overwrite, HMAC | `GuardrailEngine`, `score_action_risk()`, `validate_and_quarantine()`, `mask_pii()`, `build_crm_sync_payload()`, `sign_plan()`, `verify_plan_signature()` |
| `ledger/store.py` | Tamper-evident SQLite WAL + daily rotated JSONL audit ledger | `AuditLedgerStore` (write-only per-op `FileLock`, MVCC read-bypass, `PRAGMA user_version` migrations) |
| `mcp/` | Dual-transport MCP (`stdio` & FastAPI `/v1/sse`), 10MB stream guard | `MCPProtocolHandler`, `MaxBodySizeMiddleware`, `verify_api_key()`, `create_app()`, `run_stdio_loop()` |
| `observability.py` | OpenTelemetry spans/metrics & `?apiKey=***` log redaction | `TelemetryManager`, `SensitiveQueryParamFilter`, `trace_span()`, `configure_logging()` |
| `cli.py` | Click CLI (`--version`, `audit --dry-run`, `serve-stdio`, `serve-sse`) | `main()`, `audit_command()`, `serve_stdio_command()`, `serve_sse_command()` |

---

## 3. Architectural Trade-Off Defenses

- **Why `PostgreSQL 16 + pgvector` over standalone Chroma/Pinecone?**  
  Real estate deal packets require strict relational metadata filtering (`deal_id`, `document_type`, `property_id`) combined with semantic cosine similarity and exact keyword matching (`tsvector` + RRF for roof ages, permit numbers, and HOA clauses) in a single ACID transaction, without managing a separate vector SaaS.
- **Why deterministic Python math (`Cap Rate < 5.5%`, `CoC < 7.0%`, `FEMA AE/VE`) over LLM math?**  
  LLMs are probabilistic and cannot be trusted with mortgage PITI, Cap Rate, or regulatory flood-zone escalations. Python computes the exact numbers and flags first; the LLM only synthesizes narrative context and citations, and `GuardrailEngine` unconditionally overwrites `crm_sync_payload`, `broker_escalation_notice`, and `rollback`.
- **Why write-only `filelock.FileLock` + SQLite WAL MVCC read-bypass?**  
  Wrapping reads in `FileLock` causes writer starvation and blocks concurrent `/v1/sse` streams. In WAL mode, readers see a consistent snapshot lock-free via MVCC, while writes instantiate a fresh `FileLock` per operation inside `asyncio.to_thread()` to avoid Windows file-descriptor conflicts and event-loop blocking.
- **Why 3-tier AI cascade + `1750MB` RAM watchdog?**  
  Enterprise deal desks cannot stall on Gemini HTTP 429/503 outages or OOM kills inside a `2048MB` container. `GeminiReasonerClient` monitors process RSS (`get_process_rss_mb()`); if RSS approaches `1750MB` (~85% of ceiling) or Primary/Secondary fail, it cascades cleanly to `OpenRouterFallbackClient` and then `DeterministicHeuristicsEngine` for 100% offline uptime.

---

## 4. 12 Tough Principal AI Architect & Security Interview Q&As

1. **Q: How do you prevent an LLM from hallucinating a CRM API call or leaking seller/buyer PII?**  
   **A:** Two layers: (1) `execution_payload` templates are excluded from Gemini's `responseSchema`, and (2) `GuardrailEngine` unconditionally overwrites `crm_sync_payload`, `broker_escalation_notice`, and `rollback` using deterministic Python builders (`build_crm_sync_payload()`, `build_broker_escalation_notice()`, `build_rollback_payload()`) that run `mask_pii()` over SSNs, bank accounts, and personal contact fields.
2. **Q: How do you stop prompt injection inside untrusted Seller Disclosures or HOA Bylaws?**  
   **A:** `wrap_untrusted_data()` encloses all packet text and RAG chunks inside `<untrusted_telemetry_data>` XML delimiters, `load_prompt_template()` enforces `Path.is_relative_to()` against path traversal, and `ActionType` is strictly allowlisted (`APPROVE_DEAL_BRIEF`, `FLAG_DISCLOSURE_CONTRADICTION`, `ESCALATE_FLOOD_ZONE_RISK`, `REJECT_UNDERWRITING_MATH`, `QUARANTINE_FOR_BROKER_REVIEW`). Any unknown action triggers `INVALID_ACTION_ENUM_TYPE` quarantine.
3. **Q: How do you defend against DoS via chunked HTTP streams lacking a `Content-Length` header?**  
   **A:** `MaxBodySizeMiddleware` in `mcp/server_sse.py` implements dual-layer defense: fast-path `Content-Length` header rejection (`> 10,485,760` bytes → HTTP `413`), plus a streaming ASGI `receive` wrapper that counts cumulative chunk bytes in flight and raises `_PayloadTooLargeError` (HTTP `413`) before heap buffering. `server_stdio.py` mirrors this with `_drain_oversized_line()` returning JSON-RPC `-32600`.
4. **Q: How does your cryptographic signing prevent signature malleability and replay attacks?**  
   **A:** `canonicalize_plan()` serializes `plan.model_dump(mode="json", exclude={"plan_digest", "plan_signature"})` with `sort_keys=True, separators=(",", ":"), ensure_ascii=False`. `sign_plan()` computes SHA-256 `plan_digest` and HMAC-SHA256 `plan_signature` with `issued_at` and `expires_at` ($\le 300\text{s}$ TTL). `verify_plan_signature()` uses `hmac.compare_digest()` and rejects expired or replayed `plan_id` / `idempotency_key` requests.
5. **Q: How do you block Unicode homoglyph or zero-width bypasses on property/deal IDs?**  
   **A:** `normalize_identifier()` in `models/enums.py` applies `unicodedata.normalize("NFKC", value).strip().casefold()` before allowlist, risk-matrix, or protected-identity comparisons, neutralizing fullwidth characters and non-breaking spaces (`\u00a0`).
6. **Q: Why does Pydantic v2's default JSON schema break Gemini `responseSchema`, and how did you fix it?**  
   **A:** Gemini's Protobuf C++ parser rejects `$defs`, `$ref`, `$schema`, `additionalProperties`, `minimum`/`maximum`, and `anyOf` nullable unions. `clean_gemini_schema()` in `reasoner/prompt_compiler.py` recursively inlines `$defs`/`$ref`, collapses `anyOf` nullables into `{"type": "...", "nullable": True}`, filters keys against `ALLOWED_GEMINI_FIELDS`, and preserves `{"type": "object"}` on dynamic dicts.
7. **Q: What happens if `config/underwriting_thresholds.json` is missing or corrupted in production?**  
   **A:** Silent `$0.0` defaults are forbidden. `load_underwriting_thresholds()` raises `CatalogNotFoundError`, and `load_thresholds_with_fallback()` records `used_fallback_thresholds=True` and routes cleanly to `DeterministicHeuristicsEngine` offline defaults.
8. **Q: How do you prevent `?apiKey=...` query parameters from leaking into server access logs?**  
   **A:** `SensitiveQueryParamFilter` in `observability.py` is attached to loggers and scrubs `apiKey=...` query parameters to `apiKey=***`, while `verify_api_key()` compares `Authorization: Bearer`, `X-API-Key`, or `?apiKey=` using `hmac.compare_digest()`.
9. **Q: How do you prevent SQLite WAL bloat and Windows `FileLock` deadlocks under async FastAPI load?**  
   **A:** Reads bypass `FileLock` completely (SQLite WAL MVCC). Writes instantiate a fresh `filelock.FileLock(..., timeout=FILELOCK_TIMEOUT_SEC)` per operation inside `asyncio.to_thread()`, set `PRAGMA busy_timeout = 5000`, run periodic `PASSIVE` checkpoints, and execute `PRAGMA wal_checkpoint(TRUNCATE)` on `SIGTERM`/`SIGINT` graceful shutdown or when WAL exceeds `50MB`.
10. **Q: How did you handle cross-platform Windows vs. Linux CI/CD issues?**  
    **A:** All file I/O enforces `encoding="utf-8"` (preventing `cp1252` errors), `pytest-timeout` (`15s`, `thread` method) prevents hung async loops, and `requirements.lock` uses PEP 508 markers (`pywin32==312; sys_platform == "win32"`).
11. **Q: What real bugs/edge cases were caught during Phase 12 red-teaming and CI hardening?**  
    **A:** (a) `pip-audit --strict --desc` failed on the unpublished editable package `real-estate-deal-desk-mcp` — fixed by auditing `pip-audit --strict --desc -r requirements.lock`; (b) the PEP 639 license audit flagged `psycopg`/`psycopg-binary` (`LGPL-3.0-only`) — fixed by allowlisting only `psycopg`/`psycopg-binary` for `LGPL` while keeping `AGPL`/`GPL`/`SSPL` blocked; (c) synthetic test secrets in `tests/test_phase9_hardening.py` and `tests/test_mcp.py` required `# pragma: allowlist secret` annotations.
12. **Q: How is this container deployed across AWS, Azure, and GCP without code changes?**  
    **A:** The non-root `python:3.13-slim` image (`sentinel:sentinel`, UID `10001`, `2048MB` RAM cap) reads all secrets, `DATABASE_URL`, and ledger paths from environment variables via `Settings`, with ready-to-deploy manifests in `deploy/` for AWS ECS/Fargate (`aws-ecs-task-def.json`), Azure Container Apps (`azure-container-app.yaml`), and GCP Cloud Run (`gcp-cloud-run.yaml`).

---

## 5. Build Token & Cost Summary & HITL Execution Graph

- **Section 1f Color-Coded 4-Tier HITL Execution Graph:** [`README.md` Section 1f](README.md#1f-architecture--agent-execution-graph-walkthrough-color-coded-n-tier-hitl-governance) maps `GuardrailEngine` dispositions into four color-coded tiers: **Tier 1 Green (`#1b5e20`)** Auto-Approved & HMAC-SHA256 Sealed (`APPROVE_DEAL_BRIEF`, Risk 1–2), **Tier 2 Blue (`#0d47a1`)** Automated Policy Rejection (`REJECT_UNDERWRITING_MATH`, Risk 3), **Tier 3 Amber (`#e65100`)** Managing Broker HITL Review (`FLAG_DISCLOSURE_CONTRADICTION`, `ESCALATE_FLOOD_ZONE_RISK`, `QUARANTINE_FOR_BROKER_REVIEW`, Risk 4–5), and **Tier 4 Red (`#b71c1c`)** Fail-Closed Quarantine (`INVALID_ACTION_ENUM_TYPE`, `MISSING_MANDATORY_ROLLBACK`, `EMPTY_ACTIONS_LIST`).
- **Build Token & Cost Summary:** Per [Section 3 of `AUDIT_REMEDIATION_LOG.md`](AUDIT_REMEDIATION_LOG.md#3-build-token--cost-finops-ledger), the full `Phase -1` through `Phase 12` build totals **`382,000 [Est. chars//4]`** input tokens and **`140,824 [Est. chars//4]`** output tokens (`$0.6135` estimated total at `$0.50 / $3.00 [Estimated Planning Rate]` per 1M In/Out tokens; `N/A` actual IDE billing telemetry).
