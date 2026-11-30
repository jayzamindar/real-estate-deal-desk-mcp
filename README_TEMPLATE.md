# `<Project Name>` (`<project-slug>`)

[![Enterprise CI & Security Gate](https://github.com/<org>/<project-slug>/actions/workflows/ci.yml/badge.svg)](https://github.com/<org>/<project-slug>/actions/workflows/ci.yml)
![Python 3.13+](https://img.shields.io/badge/python-3.13%2B-blue.svg)
![Coverage >= 90%](https://img.shields.io/badge/coverage-%3E%3D90%25-brightgreen.svg)
![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)
![Release v1.0.0](https://img.shields.io/badge/release-v1.0.0-informational.svg)

> **<One-sentence bold problem-summary quote explaining the failure mode solved and the core architectural guarantee.>** <Concise 1-2 sentence overview of the runtime, transports, deterministic heuristics, 3-tier AI cascade, and cryptographic/persistence guarantees.>

---

## 1. System Architecture & Message Flow

<Summarize the end-to-end request lifecycle from ingress to guardrail sealing and ledger persistence.>

### 1a. Numbered End-to-End Data & MCP Flow (`0`–`8`)

```mermaid
flowchart LR
    N0["0. <Client / Caller>"] --> N1["1. <Transport & Auth + 10MB Guard>"]
    N1 --> N2["2. <Input Intake & Normalization>"]
    N2 --> N3["3. <Hybrid RAG + Deterministic Heuristics>"]
    N3 --> N4["4. <3-Tier AI Cascade (Primary -> Secondary -> Offline)>"]
    N4 --> N5["5. <GuardrailEngine (Enum, PII Mask, Overwrite)>"]
    N5 --> N6{"6. <Risk & Policy Gate>"}
    N6 -->|"Risk >= 3 Unmitigated or HITL"| N7["7. QUARANTINED_HITL (<Human Review>)"]
    N6 -->|"Validated & Mitigated"| N8["8. APPROVED_SEALED (Canonical HMAC-SHA256 + SQLite WAL)"]
```

### 1b. Pipeline Task Summary (`T001`–`T008`)

| Hop | Task ID | Task Name | Plain-English Description | Target Module (`src/<package_name>/`) |
|---|---|---|---|---|
| `0–1` | `T001` | `<Primary Ingress & Auth Task>` | `<Authenticate caller, enforce 10MB streaming guard, dispatch request.>` | `<mcp/server_sse.py, mcp/server_stdio.py, mcp/protocol.py>` |
| `1–2` | `T002` | `<Input Intake & Normalization>` | `<Validate strict Pydantic v2 schema, normalize Unicode NFKC, chunk inputs.>` | `<models/...>` |
| `2–3` | `T003` | `<Hybrid RAG & Deterministic Rules>` | `<Query vector + lexical RRF store and evaluate deterministic domain rules.>` | `<rag/store.py, heuristics/...>` |
| `3–4` | `T004` | `<3-Tier Resilient AI Synthesis>` | `<Wrap untrusted data in XML delimiters, sanitize schema, cascade models.>` | `<reasoner/...>` |
| `4–5` | `T005` | `<Zero-Hallucination Guardrail Overwrite>` | `<Enforce canonical ActionType Enum, mask PII, overwrite execution payloads.>` | `<guardrails/...>` |
| `5–6` | `T006` | `<Risk Scoring & Policy Gate>` | `<Score Safety Risk (1-5) and quarantine invalid or unmitigated actions.>` | `<guardrails/risk_scorer.py, guardrails/quarantine.py>` |
| `6–7` | `T007` | `<HITL Quarantine Routing>` | `<Route high-risk or unmitigated plans for human-in-the-loop sign-off.>` | `<guardrails/quarantine.py, mcp/protocol.py>` |
| `6–8` | `T008` | `<Canonical HMAC Seal & WAL Commit>` | `<Seal plan with canonical JSON HMAC-SHA256 (<=300s TTL) and persist to WAL.>` | `<guardrails/signing.py, ledger/store.py>` |

### 1c. `T001`: `<Primary Orchestration Task>` (Main Orchestration Walkthrough)

`<Concise description of the main orchestration tool/entrypoint and its business objective.>`

```mermaid
flowchart TD
    S0["0. Input & Auth Guardrails (API Key + <=10MB Stream)"] --> S1["1. Create Audit ID & Normalize NFKC"]
    S1 --> S2["2. Hybrid RAG + Deterministic Domain Heuristics"]
    S2 --> S3["3. 3-Tier AI Synthesis (Primary -> Secondary -> Offline)"]
    S3 --> S4["4. GuardrailEngine Overwrite (ActionType Enum, PII Mask, Rollback)"]
    S4 --> S5{"5. Risk >= 3 Missing Rollback or HITL?"}
    S5 -->|"6a. Yes"| S6["6. HITL Quarantine (QUARANTINED_HITL)"]
    S5 -->|"6b. No"| S7["7. Canonical HMAC-SHA256 Seal (<=300s TTL) + SQLite WAL Commit"]
```

**Screen-Share Walkthrough Guide:**
- **Zero-Trust Ingress (`Input & Auth Guardrails`):** `<Explain auth + 10MB DoS protection before token spend.>`
- **Deterministic Grounding (`Hybrid RAG + Heuristics`):** `<Explain why domain math/compliance is computed in exact Python.>`
- **Resilient AI Synthesis (`3-Tier Cascade`):** `<Explain Primary -> Secondary -> Offline fallback and RAM watchdog.>`
- **Zero-Hallucination Sealing (`GuardrailEngine & Ledger`):** `<Explain template overwriting, PII masking, HITL quarantine, and HMAC sealing.>`

### 1d. `<Domain>` Lifecycle State Machine

```mermaid
stateDiagram-v2
    [*] --> INITIALIZED: "0. Receive Input + Idempotency Key"
    INITIALIZED --> AUDITING: "1a. Auth & 10MB Guard Passed"
    INITIALIZED --> FAILED: "1b. Auth 401 / Payload > 10MB (413)"
    AUDITING --> GUARDRAIL_CHECK: "2a. Heuristics + 3-Tier AI Synthesis Complete"
    AUDITING --> FAILED: "2b. Invalid Schema / Unhandled Error"
    GUARDRAIL_CHECK --> QUARANTINED_HITL: "3a. Invalid Enum / Missing Rollback / HITL Trigger"
    GUARDRAIL_CHECK --> REJECTED: "3b. Deterministic Policy Rejection"
    GUARDRAIL_CHECK --> APPROVED_SEALED: "3c. Validated + PII Masked + HMAC-SHA256 Sealed"
    QUARANTINED_HITL --> APPROVED_SEALED: "4a. Human Reviewer Sign-Off & Reseal"
    QUARANTINED_HITL --> REJECTED: "4b. Human Reviewer Rejects"
    APPROVED_SEALED --> [*]
    REJECTED --> [*]
    FAILED --> [*]
```

### 1e. End-to-End Sequence Diagram

```mermaid
sequenceDiagram
    participant Client as <Client / Caller>
    participant Transport as <Transport Gateway>
    participant Handler as <Protocol Handler>
    participant RAG as <Hybrid RAG Store>
    participant Heuristics as <Deterministic Heuristics>
    participant Reasoner as <3-Tier AI Cascade>
    participant Guardrails as GuardrailEngine
    participant Ledger as AuditLedgerStore

    Client->>Transport: 0. <Request (Auth + <=10MB Stream)>
    Transport->>Handler: 1. <Dispatch Tool / Endpoint>
    Handler->>RAG: 2. <Hybrid Semantic + Lexical Query>
    Handler->>Heuristics: 3. <Evaluate Deterministic Domain Rules>
    Handler->>Reasoner: 4. <Prompt + Sanitized responseSchema>
    Reasoner-->>Handler: 5. <Proposed Plan>
    Handler->>Guardrails: 6. <Validate Enum, Mask PII, Overwrite Payloads, HMAC Seal>
    Guardrails->>Ledger: 7. <Write-Only FileLock INSERT (SQLite WAL + JSONL)>
    Ledger-->>Client: 8. <Signed Response>
```

### 1f. Architecture & Agent Execution Graph Walkthrough (Color-Coded N-Tier HITL Governance)

Every proposed action is evaluated through a sequential, fail-closed **N-Tier HITL Governance Graph** inside `GuardrailEngine` (`guardrails/risk_scorer.py`, `guardrails/quarantine.py`) so low-risk actions seal automatically while policy rejections, human-in-the-loop escalations, and malformed/unmitigated actions are cleanly isolated.

```mermaid
flowchart TD
    G0["0. Authenticated Request (<=10MB Stream)"] --> G1["1. NFKC Normalize + Hybrid RAG + Deterministic Heuristics"]
    G1 --> G2["2. 3-Tier AI Cascade (Primary -> Secondary -> Offline Heuristics)"]
    G2 --> G3["3. GuardrailEngine: Score Risk (1-5) & Check ActionType Allowlist"]
    G3 --> G4{"4. Valid Enum & Mitigated (if Risk >= 3)?"}
    G4 -->|"5a. No: Unknown Enum / Missing Rollback"| T4["6a. Tier 4 Fail-Closed Quarantine (INVALID_ACTION_ENUM_TYPE / MISSING_MANDATORY_ROLLBACK)"]
    G4 -->|"5b. Yes: Risk 1-2 (<Low-Risk Action>)"| T1["6b. Tier 1 Auto-Approved & HMAC-SHA256 Sealed (SQLite WAL)"]
    G4 -->|"5c. Yes: Risk 3 (<Policy Rejection Action>)"| T2["6c. Tier 2 Automated Policy Rejection & Sealed"]
    G4 -->|"5d. Yes: Risk 4-5 (<HITL Escalation Actions>)"| T3["6d. Tier 3 Human-in-the-Loop (HITL) Review"]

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
| **Tier 1: Auto-Approved & Sealed** | Green (`#1b5e20`) | `Risk 1–2` (clean domain checks) | `<APPROVE_ACTION>` (`Risk 1–2`) | Deterministic template overwrite + PII mask + canonical HMAC-SHA256 seal (`<=300s` TTL) + SQLite WAL commit |
| **Tier 2: Automated Policy Rejection** | Blue (`#0d47a1`) | `Risk 3` with validated mitigations & rollback | `<REJECT_POLICY_ACTION>` (`Risk 3`) | Deterministic rejection notice + rollback template + HMAC-SHA256 seal; no HITL override required |
| **Tier 3: Human-in-the-Loop (HITL) Review** | Amber (`#e65100`) | `Risk 4–5` with validated mitigations & rollback | `<HITL_ESCALATION_ACTIONS>` (`Risk 4–5`) | Routed to human reviewer sign-off via escalation notice before commitment |
| **Tier 4: Fail-Closed Quarantine** | Red (`#b71c1c`) | Unallowlisted action or `Risk >= 3` missing mitigations/rollback | `INVALID_ACTION_ENUM_TYPE`, `MISSING_MANDATORY_ROLLBACK` | `quarantined=True`; zero external mutation; sealed as quarantined audit record |

---

## 2. Key Architectural Highlights

1. **Dual-Transport Security & Streaming Defense:** `<Summarize transports, timing-safe auth, log redaction, and 10MB body limit.>`
2. **Hybrid RAG & Deterministic Domain Heuristics:** `<Summarize vector + lexical RRF and deterministic domain formulas.>`
3. **3-Tier Resilient AI Cascade & RAM Watchdog:** `<Summarize Primary -> Secondary -> Offline fallback and memory ceiling.>`
4. **Zero-Hallucination `GuardrailEngine` & Anti-Replay Sealing:** `<Summarize ActionType Enum, quarantine, PII masking, and canonical HMAC-SHA256.>`
5. **SQLite WAL MVCC Concurrency & Observability:** `<Summarize write-only FileLock, MVCC read-bypass, migrations, and OpenTelemetry.>`

---

## 3. Tech Stack & Architectural Rationale

| Layer | Technology | Rationale |
|---|---|---|
| **Runtime & Packaging** | Python 3.13+, `pyproject.toml`, `requirements.lock` | `<Rationale grounded in actual dependencies.>` |
| **Data Contracts** | Pydantic v2 (`extra="forbid"`, `frozen=True`) | `<Rationale.>` |
| **API & Transports** | `<FastAPI / Uvicorn / MCP / Click>` | `<Rationale.>` |
| **RAG & Ledger** | `<PostgreSQL + pgvector / SQLite WAL / filelock>` | `<Rationale.>` |
| **AI & Resilience** | `<Gemini / OpenRouter / httpx>` | `<Rationale.>` |
| **Observability** | `opentelemetry-api`, `opentelemetry-sdk` | `<Rationale.>` |
| **Quality & Security** | `ruff`, `mypy`, `pytest`, `pytest-cov`, `pip-audit` | `<Rationale.>` |

---

## 4. Project Structure & Specifications Hub

```text
<project-slug>/
├── src/<package_name>/         # Core source modules (verified against actual tree)
├── prompts/modules/            # PromptOps Markdown modules
├── config/                     # Deterministic threshold/rule catalogs
├── deploy/                     # Multi-cloud manifests & deploy scripts
├── docs/                       # URD, PRD, TRD, Architecture, Deployment, Observability
└── tests/                      # Unit, integration, hardening, and adversarial suites
```

### Core Specifications (`docs/`)
- [**User Requirements Document (`docs/URD.md`)**](docs/URD.md) — `<Role description>`
- [**Product Requirements Document (`docs/PRD.md`)**](docs/PRD.md) — `<Role description>`
- [**Technical Requirements Document (`docs/TRD.md`)**](docs/TRD.md) — `<Role description>`
- [**System Architecture (`docs/ARCHITECTURE.md`)**](docs/ARCHITECTURE.md) — `<Role description>`
- [**Multi-Cloud Deployment Guide (`docs/Cloud_Deployment_Guide.md`)**](docs/Cloud_Deployment_Guide.md) — `<Role description>`
- [**Monitoring & Observability (`docs/MONITORING_AND_OBSERVABILITY.md`)**](docs/MONITORING_AND_OBSERVABILITY.md) — `<Role description>`

### PromptOps, Governance & Audit Logs
- [**Modular Prompt Registry (`modular_prompt.md`)**](modular_prompt.md) — `<Role description>`
- [**Master Engineering Handbook (`GEMINI.md`)**](GEMINI.md) — `<Role description>`
- [**Master Production Blueprint (`Enterprise_Blueprint.md`)**](Enterprise_Blueprint.md) — `<Role description>`
- [**Interview & Architecture Cheatsheet (`CHEATSHEET.md`)**](CHEATSHEET.md) — `<45-second pitch, module recall map, trade-off defenses, and Principal AI Architect Q&As>`
- [**Compact Project Map (`PROJECT_MAP.md`)**](PROJECT_MAP.md) — `<Role description>`

---

## 5. Quickstart & Multi-Cloud Installation

### Local Environment Setup
Provide exact **POSIX (`bash`/`zsh`)** and **Windows (`PowerShell`)** venv, `.env.example`, and `pip install -e ".[dev]"` commands.

### Quickstart CLI & Transports
Provide exact verified CLI commands from `cli.py` and sample inputs from `samples/`.

### Container & Multi-Cloud Deployment
Document `Dockerfile`, `docker compose up --build`, and `deploy/` manifests.

---

## 6. Verification & Quality Gates

```bash
ruff check src/ tests/
ruff format --check src/ tests/
mypy src/
pytest -q --tb=short --cov=src/<package_name> --cov-report=term:skip-covered --cov-fail-under=90
```

Report the exact verified test count, coverage percentage, and CI status.
