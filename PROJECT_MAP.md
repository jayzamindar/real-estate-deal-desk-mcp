# Project Map — Real Estate Deal Desk MCP

> Compact repository index for targeted reads (< 60 lines).
> Runtime: Python 3.13+ | Architecture: Clean Modular Hexagonal + Dual-Transport MCP

## Governance & Specifications
- `GEMINI.md` - Master constitution, security invariants, and domain rules.
- `Enterprise_Blueprint.md` - 12-phase engineering roadmap, DoD, and active checklist.
- `Blueprint_Repo_Baseline_AuditReport.md` - 10-dimension baseline forensic audit.
- `Blueprint_Debug_Log.md` - Incident ledger and forensic loophole registry.
- `AUDIT_REMEDIATION_LOG.md` - Chronological feature and remediation ledger.
- `README.md` - Root navigation hub, architecture overview, and multi-cloud setup.
- `docs/URD.md` - User personas and end-to-end deal desk workflows.
- `docs/PRD.md` - Functional specs (FS-1..FS-8), underwriting/FEMA rules, KPIs.
- `docs/TRD.md` - `pgvector` + SQLite WAL trade-offs, Pydantic/MCP contracts, NFRs.
- `docs/ARCHITECTURE.md` - C4 container & sequence diagrams, subsystem boundaries.
- `pyproject.toml` / `requirements.lock` / `.env.example` - PEP 517/621 packaging, pinned deps, env template.

## Core Package Layout (`src/real_estate_deal_desk_mcp/`)
- `config.py` - `pydantic-settings` config, secrets, RAM/token/payload ceilings.
- `models/` - Pydantic v2 contracts (`ActionType`, `DealPacket`, `DealBriefPlan`).
- `rag/` - PostgreSQL 16 + `pgvector` hybrid cosine + `tsvector` RRF search.
- `heuristics/` - Deterministic underwriting, disclosure contradictions, FEMA compliance.
- `guardrails/` - Risk scoring (1-5), quarantine, PII masking, HMAC-SHA256 signing.
- `reasoner/` - Gemini 3.8 Flash (`responseSchema`), OpenRouter fallback, prompts.
- `ledger/` - SQLite WAL (`real_ledger.db`) write-only FileLock + MVCC read-bypass.
- `mcp/` - Dual-transport MCP server (`stdio` JSON-RPC 2.0 & FastAPI `/v1/sse`).
- `observability.py` - OpenTelemetry spans, metrics, redacted access logging.
- `cli.py` - Click CLI entrypoint (`real-estate-deal-desk-mcp`).

## Test Suite Layout (`tests/`)
- `test_schemas.py` - Pydantic v2 contracts and `ActionType` Enum allowlist.
- `test_heuristics.py` - Cap Rate, CoC, roof/water/HOA contradictions, FEMA AE/VE.
- `test_reasoner.py` - Gemini `thinkingBudget`, `responseSchema`, OpenRouter cascade.
- `test_mcp.py` - `stdio` & `/v1/sse` transports, 10MB streaming limit, auth.
- `test_ledger.py` - SQLite WAL MVCC read-bypass, migrations, JSONL rotation.
- `test_phase9_hardening.py` - Canonical HMAC-SHA256, 300s TTL, NFKC normalization.
