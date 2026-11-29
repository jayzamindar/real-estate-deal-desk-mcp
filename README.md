# Real Estate Deal Desk MCP (`real-estate-deal-desk-mcp`)

> **Enterprise Real Estate Deal Desk & Underwriting Audit Engine**  
> **Runtime:** Python 3.13+ | **Transports:** `stdio` JSON-RPC 2.0 & Authenticated FastAPI `/v1/sse` | **Container:** Non-Root `python:3.13-slim` ($\le 2048\text{ MB}$ RAM)

`real-estate-deal-desk-mcp` ingests unstructured real estate deal packets (Seller Disclosures, Home Inspections, HOA Bylaws, Rent Rolls, Property Comps), runs Hybrid RAG (`PostgreSQL 16 + pgvector`) alongside deterministic financial underwriting and FEMA flood compliance rules, synthesizes structured deal briefs via a 3-tier resilient AI cascade, and enforces Human-in-the-Loop (HITL) broker quarantine with PII-masked, HMAC-SHA256-signed CRM payloads.

---

## Navigation Hub

### Core Specifications (`docs/`)
- [**User Requirements Document (`docs/URD.md`)**](docs/URD.md) — Target personas (Transaction Coordinator, Investment Underwriting Analyst, Managing Broker) and end-to-end deal packet workflows.
- [**Product Requirements Document (`docs/PRD.md`)**](docs/PRD.md) — Functional capabilities (`FS-1`–`FS-8`), underwriting walk-away rules (`Cap Rate < 5.5%`, `Cash-on-Cash < 7.0%`), Risk Score 4 triggers, PII redaction, and KPIs.
- [**Technical Requirements Document (`docs/TRD.md`)**](docs/TRD.md) — `pgvector` + SQLite WAL trade-offs, Pydantic v2 contracts, `ActionType` Enum, Gemini `responseSchema` OpenAPI 3.0 sanitization, 10MB streaming defense, HMAC-SHA256 signing, and JSON-RPC 2.0 MCP contracts.
- [**System Architecture (`docs/ARCHITECTURE.md`)**](docs/ARCHITECTURE.md) — Mermaid C4 container and sequence diagrams, SQLite MVCC read-bypass isolation, and multi-cloud deployment boundaries.
- [**Multi-Cloud Deployment Guide (`docs/Cloud_Deployment_Guide.md`)**](docs/Cloud_Deployment_Guide.md) — End-to-end AWS ECS/Fargate, Azure Container Apps/AKS, and Google Cloud Run deployment, IAM, OIDC CI/CD, and rollback runbooks.
- [**Monitoring & Observability (`docs/MONITORING_AND_OBSERVABILITY.md`)**](docs/MONITORING_AND_OBSERVABILITY.md) — Four Golden Signals, OpenTelemetry counters/histograms, container/WAL/JSONL thresholds, AI governance, and security alert routing.
- [**Ephemeral Ledger & pgvector Guide (`docs/EPHEMERAL_LEDGER_AND_PGVECTOR_GUIDE.md`)**](docs/EPHEMERAL_LEDGER_AND_PGVECTOR_GUIDE.md) — Multi-cloud persistent volume sizing, managed PostgreSQL 16 `pgvector` setup, and SecOps logging advisories.

### Governance & Audit Logs
- [**Master Engineering Handbook (`GEMINI.md`)**](GEMINI.md) — Non-negotiable `[UNIVERSAL CORE]` security invariants and `[DOMAIN REFERENCE: REAL ESTATE DEAL DESK]` rules.
- [**Master Production Blueprint (`Enterprise_Blueprint.md`)**](Enterprise_Blueprint.md) — 12-phase engineering roadmap, Definition of Done, and active task checklist.
- [**Production Readiness Report (`Blueprint_Production_Readiness_Report.md`)**](Blueprint_Production_Readiness_Report.md) — 8-pillar SRE production readiness review (100/100 PASS).
- [**Baseline Forensic Audit (`Blueprint_Repo_Baseline_AuditReport.md`)**](Blueprint_Repo_Baseline_AuditReport.md) — 10-dimension repository baseline evaluation and technical debt backlog.
- [**Incident & Loophole Registry (`Blueprint_Debug_Log.md`)**](Blueprint_Debug_Log.md) — Active debugging ledger and forensic loophole defenses.
- [**Audit & Remediation Ledger (`AUDIT_REMEDIATION_LOG.md`)**](AUDIT_REMEDIATION_LOG.md) — Chronological record of completed milestones and security remediations.
- [**Compact Project Map (`PROJECT_MAP.md`)**](PROJECT_MAP.md) — Sub-60-line symbol and file index for targeted agent reads.

---

## Architecture Overview

1. **Ingress & Transport Security:** Dual-transport MCP (`stdio` JSON-RPC 2.0 and FastAPI `/v1/sse`) with constant-time `MCP_API_KEY` verification (`hmac.compare_digest`), redacted `?apiKey=***` access logs, and dual-layer **10MB (10,485,760 bytes)** streaming payload defense (HTTP 413 / JSON-RPC `-32600`).
2. **Hybrid RAG & Deterministic Heuristics:** PostgreSQL 16 + `pgvector` (cosine + `tsvector` RRF) paired with deterministic Python engines for Cap Rate, Cash-on-Cash Return, Monthly PITI + HOA, Seller Disclosure vs. Inspection/HOA contradictions, and FEMA Flood Zone `AE`/`VE` escalation.
3. **3-Tier AI Cascade:** Gemini 3.8 Flash High (`thinkingBudget=2048`, `maxOutputTokens=8192`, sanitized `responseSchema`) $\to$ OpenRouter (Qwen 2.5 Coder 32B with `<think>` stripping) $\to$ Offline Deterministic Heuristics.
4. **Zero-Hallucination Guardrails & Ledger:** `GuardrailEngine` enforces the canonical `ActionType` Enum, unconditionally overwrites CRM/broker/rollback payloads with PII-masked Python templates, seals plans with canonical JSON HMAC-SHA256 ($\le 300\text{s}$ anti-replay TTL), and persists to SQLite WAL (`data/real_ledger.db`) using write-only `FileLock` + MVCC read-bypass.

---

## Multi-Cloud Container Setup (AWS, Azure, Google Cloud)

The service runs as a single non-root container (`sentinel:sentinel`, UID `10001`) within a hard **2048MB RAM** ceiling (`1750MB` watchdog fallback) and supports environment-driven deployment across:
- **AWS ECS / Fargate:** Task memory `2048MB`, Amazon RDS for PostgreSQL 16 (`pgvector`), EFS mount for `data/real_ledger.db`, Secrets Manager for `PLAN_SIGNING_SECRET`, `MCP_API_KEY`, and `REAL_ESTATE_DEAL_DESK_MCP_WEBHOOK_SECRET`.
- **Microsoft Azure Container Apps / AKS:** `2Gi` memory limit, Azure Database for PostgreSQL Flexible Server (`pgvector`), Azure Files volume mount, Key Vault secrets.
- **Google Cloud Run:** `--memory 2Gi`, Cloud SQL for PostgreSQL 16 (`pgvector`), Filestore/GCS volume persistence, Secret Manager injection.

### Local Environment Setup

**POSIX (`bash`/`zsh`):**
```bash
python3.13 -m venv .venv && source .venv/bin/activate
cp .env.example .env
pip install -e ".[dev]"
```

**Windows (`PowerShell`):**
```powershell
py -3.13 -m venv .venv; .\.venv\Scripts\Activate.ps1
Copy-Item .env.example .env
pip install -e ".[dev]"
```

### Quickstart CLI Verification (`samples/`)

Run deterministic deal audits and MCP transports directly against the bundled sample packets:

```bash
# Clean deal packet -> APPROVE_DEAL_BRIEF (Risk Score 1)
real-estate-deal-desk-mcp audit samples/deal_packet_clean.json --dry-run

# Contradiction + FEMA Zone AE deal packet -> Risk Score 4 escalation
real-estate-deal-desk-mcp audit samples/deal_packet_contradiction_flood.json --dry-run

# Launch MCP stdio or authenticated SSE transport
real-estate-deal-desk-mcp serve-stdio
real-estate-deal-desk-mcp serve-sse --host 127.0.0.1 --port 8080
```
