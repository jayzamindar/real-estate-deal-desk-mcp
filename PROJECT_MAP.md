# Project Map — Real Estate Deal Desk MCP

> Compact repository index for targeted reads (< 60 lines).
> Runtime: Python 3.13+ | Architecture: Clean Modular Hexagonal + Dual-Transport MCP

## Governance & Specifications
- `GEMINI.md` - Master constitution, security invariants, and domain rules.
- `Enterprise_Blueprint.md` - 12-phase engineering roadmap, DoD, and active checklist.
- `Blueprint_Repo_Baseline_AuditReport.md` - 10-dimension baseline forensic audit.
- `Blueprint_Production_Readiness_Report.md` - 8-pillar SRE production readiness report (100/100 PASS).
- `Blueprint_Debug_Log.md` - Incident ledger and forensic loophole registry.
- `AUDIT_REMEDIATION_LOG.md` - Chronological feature and remediation ledger.
- `README.md` - Root navigation hub, architecture flows, walkthroughs, and multi-cloud setup.
- `README_TEMPLATE.md` - Reusable 6-section Principal AI Architect README blueprint template.
- `CHEATSHEET.md` - 45-second hook, module recall map, trade-off defenses, and 12 interview Q&As.
- `docs/URD.md` - User personas and end-to-end deal desk workflows.
- `docs/PRD.md` - Functional specs (FS-1..FS-8), underwriting/FEMA rules, KPIs.
- `docs/TRD.md` - `pgvector` + SQLite WAL trade-offs, Pydantic/MCP contracts, NFRs.
- `docs/ARCHITECTURE.md` - C4 container & sequence diagrams, subsystem boundaries.
- `docs/Cloud_Deployment_Guide.md` - AWS/Azure/GCP deployment, IAM, OIDC CI/CD, and rollback runbooks.
- `docs/MONITORING_AND_OBSERVABILITY.md` - Golden Signals, OTel metrics, thresholds, and alert routing.
- `docs/EPHEMERAL_LEDGER_AND_PGVECTOR_GUIDE.md` - Multi-cloud persistent volume & managed `pgvector` guide.
- [Manual Testing & Demo Runbook](docs/MANUAL_TESTING_GUIDE.md) - Step-by-step CLI, RAG, `/v1/sse`, and `stdio` manual test runbook.
- `pyproject.toml` / `requirements.lock` / `.env.example` / `config/underwriting_thresholds.json` - Packaging, deps, env, thresholds catalog.
- `.github/workflows/ci.yml` / `Dockerfile` / `.dockerignore` / `docker-compose.yml` / `docker-compose.prod.yml` - CI gates & non-root container stack.
- `deploy/` - Multi-cloud manifests (`aws-ecs-task-def.json`, `azure-container-app.yaml`, `gcp-cloud-run.yaml`) & `real-estate-deal-desk-mcp-deploy.sh`.
- `modular_prompt.md` & `prompts/modules/` - Hierarchical PromptOps registry and domain prompt modules.
- `samples/` - Bundled sample packets (`deal_packet_clean.json`, `deal_packet_contradiction_flood.json`).

## Core Package Layout (`src/real_estate_deal_desk_mcp/`)
- `config.py` - `Settings`, `get_settings()`, `CatalogNotFoundError`, fail-closed checks.
- `models/` - `ActionType`, `DealPacket`, `DealAction`, `DealBriefPlan`, `AuditLedgerEntry`.
- `rag/` - `HybridRAGStore`, `RAGChunk`, `build_chunks_from_packet` (`pgvector` + RRF).
- `heuristics/` - `DeterministicHeuristicsEngine`, underwriting, contradictions, FEMA.
- `guardrails/` - `GuardrailEngine`, `score_action_risk`, quarantine, PII masking, HMAC.
- `reasoner/` - `GeminiReasonerClient`, `OpenRouterFallbackClient`, `clean_gemini_schema`.
- `ledger/` - `AuditLedgerStore` (SQLite WAL write-only `FileLock`, MVCC read-bypass, JSONL rotation/pruning).
- `mcp/` - `MCPProtocolHandler`, `run_stdio_loop` (JSON-RPC 2.0), & `create_app` (FastAPI `/v1/sse` + 10MB guard).
- `observability.py` - `TelemetryManager`, `trace_span`, `SensitiveQueryParamFilter`, stderr logging.
- `cli.py` - Click CLI (`audit`, `serve-stdio`, `serve-sse`).

## Test Suite Layout (`tests/`)
- `test_schemas.py` - Pydantic v2 contracts and `ActionType` Enum allowlist.
- `test_heuristics.py` - Cap Rate, CoC, roof/water/HOA contradictions, FEMA AE/VE, catalog fallback.
- `test_guardrails.py` - Quarantine, PII masking, execution overwrite, canonical HMAC, idempotency, dry-run.
- `test_reasoner.py` - Gemini `thinkingBudget`, `responseSchema`, OpenRouter cascade.
- `test_mcp.py` - `stdio` & `/v1/sse` transports, 10MB streaming limit, auth.
- `test_ledger.py` - SQLite WAL MVCC read-bypass, migrations, JSONL rotation.
- `test_cli.py` - Click CLI (`--version`, `audit --dry-run`, `serve-stdio`, `serve-sse`).
- `test_deployment.py` - Production compose, AWS/Azure/GCP manifests, deploy script, `/ready` probe.
- `test_phase9_hardening.py` - Phase 9 security regression suite (SSE auth, 10MB guard, HMAC/TTL/NFKC, heuristics, quarantine/PII, Gemini schema, OpenRouter).
- `test_adversarial_audit.py` - Phase 12 adversarial red-team regression suite & sample packet verification.
