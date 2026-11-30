# Real Estate Deal Desk MCP (`real-estate-deal-desk-mcp`)

[![Enterprise CI & Security Gate](https://github.com/jayzamindar/real-estate-deal-desk-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/jayzamindar/real-estate-deal-desk-mcp/actions/workflows/ci.yml)
![Python 3.13+](https://img.shields.io/badge/python-3.13%2B-blue.svg)
![Coverage 93.60%](https://img.shields.io/badge/coverage-93.60%25-brightgreen.svg)
![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)
![Release v1.0.0](https://img.shields.io/badge/release-v1.0.0-informational.svg)

> **Real estate transactions fail silently when unstructured Seller Disclosures, Home Inspections, HOA Bylaws, and Rent Rolls contradict each other—or when AI agents hallucinate underwriting math and unmasked CRM payloads.** `real-estate-deal-desk-mcp` is an enterprise-grade, dual-transport Model Context Protocol (MCP) server and deterministic deal-auditing engine that fuses Hybrid RAG (`PostgreSQL 16 + pgvector`), exact Python financial/FEMA heuristics, a 3-tier resilient AI cascade, and a zero-hallucination `GuardrailEngine` with canonical HMAC-SHA256 sealing and SQLite WAL auditability inside a non-root $\le 2048\text{ MB}$ container.

---

## 1. System Architecture & Message Flow

Every deal packet enters through an authenticated, size-bounded MCP transport (`stdio` JSON-RPC 2.0 or FastAPI `/v1/sse` + `/v1/messages`), passes through Hybrid RAG indexing and deterministic underwriting/FEMA checks, is evaluated by the 3-tier AI cascade, and is deterministically sealed by `GuardrailEngine` before persistence to the SQLite WAL + JSONL audit ledger.

### 1a. Numbered End-to-End Data & MCP Flow (`0`–`8`)

```mermaid
flowchart LR
    N0["0. MCP Client / Broker"] --> N1["1. MCP Transport & Auth + 10MB Guard"]
    N1 --> N2["2. Deal Packet Intake & Chunking"]
    N2 --> N3["3. Hybrid RAG pgvector + Deterministic Underwriting / Contradiction / FEMA"]
    N3 --> N4["4. 3-Tier AI Cascade (Gemini -> OpenRouter -> Offline Heuristics)"]
    N4 --> N5["5. GuardrailEngine (Enum, PII Mask, Deterministic Overwrite)"]
    N5 --> N6{"6. Risk & Policy Gate"}
    N6 -->|"Risk >= 3 Unmitigated or Risk 4 HITL"| N7["7. QUARANTINED_HITL (Managing Broker Sign-Off)"]
    N6 -->|"Validated & Mitigated"| N8["8. APPROVED_SEALED (Canonical HMAC-SHA256 + SQLite WAL)"]
```

### 1b. Pipeline Task Summary (`T001`–`T008`)

| Hop | Task ID | Task Name | Plain-English Description | Target Module (`src/real_estate_deal_desk_mcp/`) |
|---|---|---|---|---|
| `0–1` | `T001` | Audit Property Deal (Ingress & Auth) | Authenticate `MCP_API_KEY` via `hmac.compare_digest`, enforce 10MB streaming body limit, and dispatch JSON-RPC 2.0 call. | `mcp/server_sse.py`, `mcp/server_stdio.py`, `mcp/protocol.py` |
| `1–2` | `T002` | Deal Packet Intake & NFKC Normalization | Validate strict Pydantic v2 `DealPacket` schema (`extra="forbid"`), normalize Unicode NFKC, and chunk packet documents. | `models/deal_packet.py`, `rag/store.py` |
| `2–3` | `T003` | Hybrid RAG & Deterministic Heuristics | Query `pgvector` cosine + `tsvector` RRF and compute Cap Rate, CoC, PITI+HOA, contradictions, and FEMA `AE`/`VE`. | `rag/store.py`, `heuristics/engine.py`, `heuristics/underwriting.py`, `heuristics/contradiction_rules.py`, `heuristics/geo_compliance.py` |
| `3–4` | `T004` | 3-Tier Resilient AI Synthesis | Wrap untrusted data in `<untrusted_telemetry_data>`, sanitize `responseSchema`, and cascade Gemini → OpenRouter → Offline Heuristics. | `reasoner/prompt_compiler.py`, `reasoner/client.py`, `reasoner/openrouter.py` |
| `4–5` | `T005` | Zero-Hallucination Guardrail Overwrite | Enforce the 5-value `ActionType` Enum, mask PII, and unconditionally overwrite CRM, broker notice, and rollback payloads. | `guardrails/__init__.py`, `guardrails/crm_payload.py`, `guardrails/rollback.py` |
| `5–6` | `T006` | Risk Scoring & Policy Gate | Score Safety Risk (`1–5`) and quarantine unallowlisted actions or Risk $\ge 3$ actions missing mandatory rollbacks. | `guardrails/risk_scorer.py`, `guardrails/quarantine.py` |
| `6–7` | `T007` | HITL Broker Quarantine Routing | Route Risk 4 (`ESCALATE_FLOOD_ZONE_RISK` / `QUARANTINE_FOR_BROKER_REVIEW`) or unmitigated plans for Managing Broker sign-off. | `guardrails/quarantine.py`, `mcp/protocol.py` |
| `6–8` | `T008` | Canonical HMAC Seal & SQLite WAL Commit | Seal plan with canonical JSON SHA-256 + HMAC-SHA256 ($\le 300\text{s}$ TTL) and commit via write-only `FileLock` to SQLite WAL + JSONL. | `guardrails/signing.py`, `ledger/store.py` |

### 1c. `T001`: Audit Property Deal (Main Orchestration Walkthrough)

`T001` (`audit_property_deal`) is the primary end-to-end orchestration path that turns raw, untrusted real estate deal documents into a cryptographically sealed, broker-ready audit decision.

```mermaid
flowchart TD
    S0["0. Input & Auth Guardrails (MCP_API_KEY + <=10MB Stream)"] --> S1["1. Create Deal Audit ID & Normalize NFKC"]
    S1 --> S2["2. Hybrid RAG (pgvector RRF) + Deterministic Heuristics (Cap Rate, CoC, FEMA)"]
    S2 --> S3["3. 3-Tier AI Synthesis (Gemini 3.8 Flash -> OpenRouter -> Offline Heuristics)"]
    S3 --> S4["4. GuardrailEngine Overwrite (ActionType Enum, PII Mask, Rollback Check)"]
    S4 --> S5{"5. Risk >= 3 Missing Rollback or Risk 4 HITL?"}
    S5 -->|"6a. Yes"| S6["6. HITL Quarantine (QUARANTINED_HITL) + Broker Escalation Notice"]
    S5 -->|"6b. No"| S7["7. Canonical HMAC-SHA256 Seal (<=300s TTL) + SQLite WAL Commit"]
```

**Screen-Share Walkthrough Guide:**
- **Zero-Trust Ingress (`Input & Auth Guardrails`):** Blocks unauthorized callers and 10MB+ memory-exhaustion payloads at the transport edge before any document parsing or LLM tokens are spent.
- **Deterministic Grounding (`Hybrid RAG + Heuristics`):** Guarantees financial math (Cap Rate `< 5.5%`, Cash-on-Cash `< 7.0%`), Seller Disclosure vs. Inspection roof/water/HOA contradictions, and FEMA `AE`/`VE` flood compliance are computed in exact Python—never guessed by an LLM.
- **Resilient AI Synthesis (`3-Tier Cascade`):** Combines Gemini 3.8 Flash High deep thinking (`thinkingBudget=2048`) with automatic OpenRouter and 100% offline deterministic fallbacks so deal desks never stall during API outages or memory spikes.
- **Zero-Hallucination Sealing (`GuardrailEngine & Ledger`):** Strips LLM-synthesized CRM/rollback payloads, masks seller/buyer PII, routes high-risk deals to Managing Broker review, and seals every decision with an anti-replay HMAC-SHA256 signature in SQLite WAL.

### 1d. Deal Audit Lifecycle State Machine

```mermaid
stateDiagram-v2
    [*] --> INITIALIZED: "0. Receive DealPacket + Idempotency Key"
    INITIALIZED --> AUDITING: "1a. Auth & 10MB Guard Passed"
    INITIALIZED --> FAILED: "1b. Auth 401 / Payload > 10MB (413)"
    AUDITING --> GUARDRAIL_CHECK: "2a. Heuristics + 3-Tier AI Synthesis Complete"
    AUDITING --> FAILED: "2b. Invalid Schema / Unhandled Error"
    GUARDRAIL_CHECK --> QUARANTINED_HITL: "3a. Invalid Enum / Missing Rollback / Risk 4 HITL"
    GUARDRAIL_CHECK --> REJECTED: "3b. REJECT_UNDERWRITING_MATH (Cap < 5.5% or CoC < 7.0%)"
    GUARDRAIL_CHECK --> APPROVED_SEALED: "3c. Validated + PII Masked + HMAC-SHA256 Sealed"
    QUARANTINED_HITL --> APPROVED_SEALED: "4a. Managing Broker Sign-Off & Reseal"
    QUARANTINED_HITL --> REJECTED: "4b. Managing Broker Rejects Deal"
    APPROVED_SEALED --> [*]
    REJECTED --> [*]
    FAILED --> [*]
```

### 1e. End-to-End Sequence Diagram

```mermaid
sequenceDiagram
    participant Client as MCP Client / Broker UI
    participant Transport as MCP Transport (stdio / FastAPI SSE)
    participant Handler as MCPProtocolHandler
    participant RAG as HybridRAGStore (pgvector + RRF)
    participant Heuristics as DeterministicHeuristicsEngine
    participant Reasoner as 3-Tier AI Cascade (Gemini -> OpenRouter -> Heuristics)
    participant Guardrails as GuardrailEngine (HMAC + Quarantine)
    participant Ledger as AuditLedgerStore (SQLite WAL + JSONL)

    Client->>Transport: 0. JSON-RPC 2.0 Request (API Key + <=10MB Stream)
    Transport->>Transport: 1. hmac.compare_digest() + Byte Counter Guard
    Transport->>Handler: 2. Dispatch Tool (ingest_deal_packet / audit_property_deal / generate_deal_brief)
    Handler->>RAG: 3. Chunk & Index Packet (Cosine + tsvector RRF)
    Handler->>Heuristics: 4. Evaluate Cap Rate, CoC, PITI+HOA, Contradictions, FEMA AE/VE
    Handler->>Reasoner: 5. Prompt (<untrusted_telemetry_data>) + Sanitized responseSchema
    alt 5a. Primary (Gemini 3.8 Flash High) Fails or RAM >= 1750MB
        Reasoner->>Reasoner: 5b. Cascade to OpenRouter (Qwen 2.5 Coder 32B) -> Offline Heuristics
    end
    Reasoner-->>Handler: 6. Proposed DealBriefPlan
    Handler->>Guardrails: 7. Validate ActionType Enum, Risk (1-5), Rollback, NFKC & PII Masking
    Guardrails->>Guardrails: 8. Overwrite CRM/Broker/Rollback Templates + HMAC-SHA256 (<=300s TTL)
    Guardrails->>Ledger: 9. Write-Only FileLock INSERT (SQLite WAL + JSONL)
    Ledger-->>Client: 10. Signed DealBriefPlan + Audit Summary
```

### 1f. Architecture & Agent Execution Graph Walkthrough (Color-Coded N-Tier HITL Governance)

Every proposed deal action is evaluated through a sequential, fail-closed **4-Tier HITL Governance Graph** inside [`GuardrailEngine`](src/real_estate_deal_desk_mcp/guardrails/__init__.py) ([`risk_scorer.py`](src/real_estate_deal_desk_mcp/guardrails/risk_scorer.py), [`quarantine.py`](src/real_estate_deal_desk_mcp/guardrails/quarantine.py)) so low-risk deals seal automatically while underwriting rejections, Managing Broker escalations, and malformed/unmitigated actions are cleanly isolated.

```mermaid
flowchart TD
    G0["0. Authenticated MCP Request (<=10MB Stream)"] --> G1["1. NFKC Normalize + Hybrid RAG (pgvector + pypdf) + Heuristics"]
    G1 --> G2["2. 3-Tier AI Cascade (Gemini -> OpenRouter -> Offline Heuristics)"]
    G2 --> G3["3. GuardrailEngine: Score Risk (1-5) & Check ActionType Allowlist"]
    G3 --> G4{"4. Valid Enum & Mitigated (if Risk >= 3)?"}
    G4 -->|"5a. No: Unknown Enum / Missing Rollback / Empty"| T4["6a. Tier 4 Fail-Closed Quarantine (INVALID_ACTION_ENUM_TYPE / MISSING_MANDATORY_ROLLBACK)"]
    G4 -->|"5b. Yes: Risk 1-2 (APPROVE_DEAL_BRIEF)"| T1["6b. Tier 1 Auto-Approved & HMAC-SHA256 Sealed (SQLite WAL)"]
    G4 -->|"5c. Yes: Risk 3 (REJECT_UNDERWRITING_MATH)"| T2["6c. Tier 2 Automated Policy Rejection & Sealed (Cap < 5.5% or CoC < 7.0%)"]
    G4 -->|"5d. Yes: Risk 4-5 (Flood / Contradiction / Broker Review)"| T3["6d. Tier 3 Managing Broker HITL Review (ESCALATE_FLOOD_ZONE_RISK / FLAG_DISCLOSURE_CONTRADICTION / QUARANTINE_FOR_BROKER_REVIEW)"]

    classDef tier1 fill:#1b5e20,stroke:#0d3b12,color:#ffffff,stroke-width:2px;
    classDef tier2 fill:#0d47a1,stroke:#072a66,color:#ffffff,stroke-width:2px;
    classDef tier3 fill:#e65100,stroke:#8f3200,color:#ffffff,stroke-width:2px;
    classDef tier4 fill:#b71c1c,stroke:#6e1010,color:#ffffff,stroke-width:2px;

    class T1 tier1;
    class T2 tier2;
    class T3 tier3;
    class T4 tier4;
```

| Governance Tier | Color Badge | Risk Score & Trigger Condition | Canonical `ActionType` / Quarantine Reason | Execution & HITL Disposition |
|---|---|---|---|---|
| **Tier 1: Auto-Approved & Sealed** | Green (`#1b5e20`) | `Risk 1–2` (clean underwriting, zero contradictions, non-`AE`/`VE` flood zone) | `APPROVE_DEAL_BRIEF` (`Risk 1`) | Deterministic CRM/rollback overwrite + PII mask + canonical HMAC-SHA256 seal (`<=300s` TTL) + SQLite WAL commit |
| **Tier 2: Automated Policy Rejection** | Blue (`#0d47a1`) | `Risk 3` with validated mitigations & rollback (`Cap Rate < 5.5%` or `CoC < 7.0%`) | `REJECT_UNDERWRITING_MATH` (`Risk 3`) | Deterministic rejection notice + rollback template + HMAC-SHA256 seal; no HITL override required |
| **Tier 3: Managing Broker HITL Review** | Amber (`#e65100`) | `Risk 4–5` with validated mitigations & rollback (FEMA `AE`/`VE`, doc mismatch, broker review) | `FLAG_DISCLOSURE_CONTRADICTION` (`4`), `ESCALATE_FLOOD_ZONE_RISK` (`4`), `QUARANTINE_FOR_BROKER_REVIEW` (`5`) | Routed to Managing Broker HITL sign-off via `broker_escalation_notice` before CRM commitment |
| **Tier 4: Fail-Closed Quarantine** | Red (`#b71c1c`) | Unallowlisted action, `Risk >= 3` missing mitigations/rollback, or empty actions list | `INVALID_ACTION_ENUM_TYPE`, `MISSING_MANDATORY_ROLLBACK`, `EMPTY_ACTIONS_LIST` | `quarantined=True`; zero CRM mutation; sealed as quarantined audit record in SQLite WAL + JSONL |

---

## 2. Key Architectural Highlights

1. **Dual-Transport MCP & Streaming Defense (`mcp/`):**
   - Exposes `stdio` JSON-RPC 2.0 (`serve-stdio` via `mcp`) and non-blocking FastAPI + `uvicorn` streaming SSE (`serve-sse` with `/health`, `/v1/health`, `/ready`, `/v1/ready`, `/sse`, `/v1/sse`, `/messages`, `/v1/messages` using Starlette `StreamingResponse`).
   - Enforces timing-safe `MCP_API_KEY` verification (`hmac.compare_digest`), `SensitiveQueryParamFilter` (`?apiKey=***` log redaction), and a dual-layer **10MB (10,485,760 bytes)** fast-path + streaming chunk-counter defense returning HTTP `413` / JSON-RPC `-32600`.
2. **Hybrid RAG & Deterministic Domain Heuristics (`rag/`, `heuristics/`):**
   - `HybridRAGStore` combines `PostgreSQL 16 + pgvector` (`psycopg[binary]`, `pgvector`) cosine similarity with `tsvector` full-text search via Reciprocal Rank Fusion (RRF), plus `pypdf` PDF document extraction and an in-memory fallback for zero-dependency CI.
   - `DeterministicHeuristicsEngine` computes exact Cap Rate ($\text{NOI} / \text{Purchase Price}$), Cash-on-Cash Return, and Monthly PITI + HOA (`REJECT_UNDERWRITING_MATH` when Cap Rate $< 5.5\%$ or Cash-on-Cash $< 7.0\%$), detects cross-document contradictions (water intrusion, foundation defects, roof age delta $> 3$ years, unpermitted work, HOA rental bans), and escalates FEMA Flood Zones `AE`/`VE` (Risk Score `4`).
3. **3-Tier Resilient AI Cascade & RAM Watchdog (`reasoner/`):**
   - **Primary:** Google Gemini (`GEMINI_MODEL_NAME`, default `gemini-3.8-flash-high`) with `thinkingBudget=2048`, `maxOutputTokens=8192`, OpenAPI 3.0 allowlist-sanitized `responseSchema`, and exponential backoff with jitter.
   - **Secondary:** OpenRouter (`openrouter/qwen-2.5-coder-32b-instruct`) with automatic `<think>...</think>` stripping.
   - **Tertiary:** 100% offline `DeterministicHeuristicsEngine` triggered automatically on API outage, `CatalogNotFoundError`, or `1750MB` RAM ceiling watchdog breach.
4. **Zero-Hallucination `GuardrailEngine` & Anti-Replay Sealing (`guardrails/`):**
   - Strictly enforces the 5-value `ActionType` Enum (`APPROVE_DEAL_BRIEF`, `FLAG_DISCLOSURE_CONTRADICTION`, `ESCALATE_FLOOD_ZONE_RISK`, `REJECT_UNDERWRITING_MATH`, `QUARANTINE_FOR_BROKER_REVIEW`).
   - Quarantines unknown actions (`INVALID_ACTION_ENUM_TYPE`) and Risk $\ge 3$ actions missing validated rollback steps (`MISSING_MANDATORY_ROLLBACK`).
   - Unconditionally overwrites `crm_sync_payload`, `broker_escalation_notice`, and `rollback` with PII-masked Python templates, normalizes identifiers with Unicode NFKC, and seals plans with canonical JSON SHA-256 + HMAC-SHA256 ($\le 300\text{s}$ anti-replay TTL and idempotent deduplication).
5. **SQLite WAL MVCC Concurrency & Observability (`ledger/`, `observability.py`):**
   - Wraps SQLite WAL (`data/real_ledger.db`) **write mutations only** in per-operation `filelock.FileLock` offloaded via `asyncio.to_thread()`, while **reads bypass `FileLock`** using native SQLite MVCC.
   - Enforces `PRAGMA user_version` idempotent migrations, periodic `PASSIVE` / shutdown `TRUNCATE` WAL checkpoints, size-bounded JSONL audit log rotation (`audit_logs/`), and OpenTelemetry spans/metrics.

---

## 3. Tech Stack & Architectural Rationale

| Layer | Technology | Rationale |
|---|---|---|
| **Runtime & Packaging** | Python 3.13+, `pyproject.toml`, `requirements.lock` | Modern typing, `asyncio` performance, and deterministic supply-chain pinning. |
| **Data Contracts** | Pydantic v2 (`extra="forbid"`, `frozen=True`), `pydantic-settings` | Immutable, strict schema validation across MCP, RAG, Reasoner, and Ledger boundaries. |
| **API & MCP Transports** | `mcp`, `fastapi`, `uvicorn[standard]`, `click` | Native `stdio` JSON-RPC 2.0 + non-blocking `/v1/sse` HTTP gateway (`StreamingResponse`) with streaming 10MB guard. |
| **Hybrid RAG & Ledger** | `psycopg[binary]`, `pgvector`, `pypdf`, SQLite WAL, `filelock` | Hybrid semantic + lexical RRF search + PDF extraction paired with zero-dependency MVCC audit persistence. |
| **AI & HTTP Resilience** | `httpx`, Gemini `responseSchema`, OpenRouter fallback | Async timeout/retry control, Protobuf-safe schema sanitization, and 100% offline fallback. |
| **Observability** | `opentelemetry-api`, `opentelemetry-sdk` | Four Golden Signals, trace spans, and sanitized structured JSON logs on `stderr`. |
| **Quality & Security Gates** | `ruff`, `mypy`, `pytest`, `pytest-asyncio`, `pytest-cov`, `pytest-timeout`, `pip-audit` | Enforces formatting, strict static typing, $\ge 90\%$ coverage, 15s thread timeouts, and CVE/license/secret gates. |

---

## 4. Project Structure & Specifications Hub

```text
real-estate-deal-desk-mcp/
├── src/real_estate_deal_desk_mcp/
│   ├── cli.py                  # Click CLI (audit, serve-stdio, serve-sse)
│   ├── config.py               # Settings, CatalogNotFoundError, fail-closed prod checks
│   ├── observability.py        # OpenTelemetry TelemetryManager & SensitiveQueryParamFilter
│   ├── models/                 # ActionType Enum, DealPacket, DealAction, DealBriefPlan, AuditLedgerEntry
│   ├── rag/                    # HybridRAGStore (PostgreSQL 16 + pgvector cosine/tsvector RRF)
│   ├── heuristics/             # Underwriting math, cross-doc contradictions, FEMA AE/VE compliance
│   ├── reasoner/               # GeminiReasonerClient, OpenRouterFallbackClient, prompt_compiler
│   ├── guardrails/             # Risk scorer, quarantine, PII masking, CRM/rollback overwrite, HMAC signing
│   ├── ledger/                 # AuditLedgerStore (SQLite WAL write-only FileLock + MVCC reads + JSONL)
│   └── mcp/                    # MCPProtocolHandler, stdio JSON-RPC 2.0, FastAPI /v1/sse server
├── prompts/modules/            # UTF-8 PromptOps modules protected by Path.is_relative_to()
├── config/                     # underwriting_thresholds.json deterministic rule catalog
├── samples/                    # Bundled clean & contradiction/flood DealPacket JSON fixtures
├── deploy/                     # AWS ECS/Fargate, Azure Container Apps, GCP Cloud Run manifests & deploy script
├── docs/                       # URD, PRD, TRD, Architecture, Cloud Deployment, Observability, Ledger guides
└── tests/                      # 80 unit, integration, hardening, deployment, and adversarial tests
```

### Core Specifications (`docs/`)
- [**User Requirements Document (`docs/URD.md`)**](docs/URD.md) — Target personas (Transaction Coordinator, Investment Underwriting Analyst, Managing Broker) and end-to-end deal packet workflows.
- [**Product Requirements Document (`docs/PRD.md`)**](docs/PRD.md) — Functional capabilities (`FS-1`–`FS-8`), underwriting walk-away rules (`Cap Rate < 5.5%`, `Cash-on-Cash < 7.0%`), Risk Score 4 triggers, PII redaction, and KPIs.
- [**Technical Requirements Document (`docs/TRD.md`)**](docs/TRD.md) — `pgvector` + SQLite WAL trade-offs, Pydantic v2 contracts, `ActionType` Enum, Gemini `responseSchema` OpenAPI 3.0 sanitization, 10MB streaming defense, HMAC-SHA256 signing, and JSON-RPC 2.0 MCP contracts.
- [**System Architecture (`docs/ARCHITECTURE.md`)**](docs/ARCHITECTURE.md) — Mermaid C4 container and sequence diagrams, SQLite MVCC read-bypass isolation, and multi-cloud deployment boundaries.
- [**Multi-Cloud Deployment Guide (`docs/Cloud_Deployment_Guide.md`)**](docs/Cloud_Deployment_Guide.md) — End-to-end AWS ECS/Fargate, Azure Container Apps/AKS, and Google Cloud Run deployment, IAM, OIDC CI/CD, and rollback runbooks.
- [**Monitoring & Observability (`docs/MONITORING_AND_OBSERVABILITY.md`)**](docs/MONITORING_AND_OBSERVABILITY.md) — Four Golden Signals, OpenTelemetry counters/histograms, container/WAL/JSONL thresholds, AI governance, and security alert routing.
- [**Ephemeral Ledger & pgvector Guide (`docs/EPHEMERAL_LEDGER_AND_PGVECTOR_GUIDE.md`)**](docs/EPHEMERAL_LEDGER_AND_PGVECTOR_GUIDE.md) — Multi-cloud persistent volume sizing, managed PostgreSQL 16 `pgvector` setup, and SecOps logging advisories.
- [**Manual Testing & Demo Runbook (`docs/MANUAL_TESTING_GUIDE.md`)**](docs/MANUAL_TESTING_GUIDE.md) — Copy-pasteable CLI, underwriting math, Hybrid RAG (`pgvector`), `/v1/sse` auth/413 guardrails, and `stdio` JSON-RPC 2.0 manual test runbook.

### PromptOps, Governance & Audit Logs
- [**Modular Prompt Registry (`modular_prompt.md`)**](modular_prompt.md) — Hierarchical PromptOps index for [`prompts/modules/`](prompts/modules/deal_audit_system.md), `<untrusted_telemetry_data>` wrapping, and schema invariants.
- [**Master Engineering Handbook (`GEMINI.md`)**](GEMINI.md) — Non-negotiable `[UNIVERSAL CORE]` security invariants and `[DOMAIN REFERENCE: REAL ESTATE DEAL DESK]` rules.
- [**Master Production Blueprint (`Enterprise_Blueprint.md`)**](Enterprise_Blueprint.md) — 12-phase engineering roadmap, Definition of Done, and active task checklist.
- [**Production Readiness Report (`Blueprint_Production_Readiness_Report.md`)**](Blueprint_Production_Readiness_Report.md) — 8-pillar SRE production readiness review (`100/100 PASS`).
- [**Baseline Forensic Audit (`Blueprint_Repo_Baseline_AuditReport.md`)**](Blueprint_Repo_Baseline_AuditReport.md) — 10-dimension repository baseline evaluation and technical debt backlog.
- [**Incident & Loophole Registry (`Blueprint_Debug_Log.md`)**](Blueprint_Debug_Log.md) — Active debugging ledger and forensic loophole defenses.
- [**Audit & Remediation Ledger (`AUDIT_REMEDIATION_LOG.md`)**](AUDIT_REMEDIATION_LOG.md) — Chronological record of completed milestones and security remediations.
- [**Interview & Architecture Cheatsheet (`CHEATSHEET.md`)**](CHEATSHEET.md) — 45-second screen-share pitch, module recall map, trade-off defenses, and 12 Principal AI Architect Q&As.
- [**Compact Project Map (`PROJECT_MAP.md`)**](PROJECT_MAP.md) — Sub-60-line symbol and file index for targeted agent reads.

---

## 5. Quickstart & Multi-Cloud Installation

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

### Quickstart CLI & MCP Transports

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

### Container & Multi-Cloud Deployment

The service builds on `python:3.13-slim` as a non-root user (`sentinel:sentinel`, UID `10001`) with a **2048MB RAM** ceiling (`1750MB` watchdog fallback):

```bash
# Local container stack (API + PostgreSQL 16 pgvector)
docker compose up --build
```

Production manifests for **AWS ECS/Fargate**, **Azure Container Apps/AKS**, and **Google Cloud Run** live under `deploy/` alongside [`deploy/real-estate-deal-desk-mcp-deploy.sh`](deploy/real-estate-deal-desk-mcp-deploy.sh).

---

## 6. Verification & Quality Gates

Run the full CI verification suite locally before committing:

```bash
ruff check src/ tests/
ruff format --check src/ tests/
mypy src/
pytest -q --tb=short --cov=src/real_estate_deal_desk_mcp --cov-report=term:skip-covered --cov-fail-under=90
```

Verified baseline: `80 passed` with `93.60%` total statement coverage (`>= 90%` gate enforced) and green `Enterprise CI & Security Gate` runs on Python `3.13` and `3.14`.
