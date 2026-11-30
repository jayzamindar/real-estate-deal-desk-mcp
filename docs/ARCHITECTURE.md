# System Architecture (`docs/ARCHITECTURE.md`)

**Project:** Real Estate Deal Desk MCP (`real-estate-deal-desk-mcp`)  
**Version:** 1.0.0  
**Status:** Approved Baseline Specification  
**Architecture Style:** Clean Modular Hexagonal + Dual-Transport MCP

---

## 1. Architectural Overview

`real-estate-deal-desk-mcp` is designed around **strict separation between AI reasoning and deterministic execution**. Untrusted deal packet text is isolated, PII-masked, and evaluated across a 3-tier resilient cascade (Gemini 3.8 Flash High $\to$ OpenRouter Qwen $\to$ Offline Deterministic Heuristics), while all financial math, FEMA flood compliance, cross-document contradiction rules, CRM sync payloads, and cryptographic HMAC-SHA256 signatures are executed deterministically in Python.

---

## 2. C4 Container Diagram

```mermaid
flowchart TB
    subgraph Clients["MCP & CLI Clients"]
        IDE["Desktop MCP Client (stdio JSON-RPC 2.0)"]
        Portal["Brokerage Deal Portal (HTTPS /v1/sse)"]
        CLI["Click CLI Runner (real-estate-deal-desk-mcp)"]
    end

    subgraph Container["Portable Non-Root Container (python:3.13-slim | <= 2048MB RAM | UID 10001)"]
        Gateway["Transport Gateway (server_stdio.py / server_sse.py)\n10MB Streaming Guard + Timing-Safe Auth"]
        PII["PII & NFKC Guardrail\nUnicode NFKC + SSN/Bank Masking"]
        RAG["Hybrid RAG Engine (rag/)\nRRF Cosine + tsvector + SQL Filter"]
        Heuristics["Deterministic Heuristics (heuristics/)\nUnderwriting Math + Contradictions + FEMA"]
        Reasoner["3-Tier Reasoner Cascade (reasoner/)\nGemini 3.8 Flash -> OpenRouter -> Offline"]
        Guardrail["GuardrailEngine (guardrails/)\nActionType Enum + Risk 1-5 + Quarantine\nDeterministic Payload Overwrite + HMAC-SHA256"]
        Ledger["Audit Ledger Store (ledger/store.py)\nWrite-Only FileLock + asyncio.to_thread()\nMVCC Read-Bypass"]
        OTel["OpenTelemetry (observability.py)\nSpans, Metrics, Redacted Logs"]
    end

    subgraph Data["Persistence & External Services"]
        PG["PostgreSQL 16 + pgvector\n(Disclosures, Inspections, HOA, Comps)"]
        SQLite["SQLite WAL Ledger\n(data/real_ledger.db)"]
        JSONL["Daily Rotated JSONL\n(audit_logs/audit-YYYY-MM-DD.jsonl)"]
        Gemini["Google Gemini API\n(thinkingBudget=2048, maxOutputTokens=8192)"]
        OpenRouter["OpenRouter API\n(Qwen 2.5 Coder 32B Fallback)"]
    end

    IDE -->|"0. stdio JSON-RPC"| Gateway
    Portal -->|"0. HTTPS /v1/sse"| Gateway
    CLI -->|"0. Direct CLI"| PII
    Gateway -->|"1. Auth + 10MB Guard"| PII
    PII -->|"2. NFKC + PII Mask"| RAG
    PII -->|"2. NFKC + PII Mask"| Heuristics
    RAG <-->|"3. Cosine + tsvector RRF"| PG
    RAG -->|"4. Grounded Context"| Reasoner
    Heuristics -->|"4. Rules + FEMA"| Reasoner
    Reasoner <-->|"5a. Primary LLM"| Gemini
    Reasoner <-->|"5b. Secondary LLM"| OpenRouter
    Reasoner -->|"6. Proposed Plan"| Guardrail
    Heuristics -->|"6. Deterministic Flags"| Guardrail
    Guardrail -->|"7. Sealed Plan"| Ledger
    Ledger -->|"8a. SQLite WAL"| SQLite
    Ledger -->|"8b. Daily JSONL"| JSONL
    Gateway -->|"OTel Telemetry"| OTel
    Guardrail -->|"OTel Telemetry"| OTel
```

---

## 3. End-to-End Deal Audit Sequence Diagram

```mermaid
sequenceDiagram
    actor TC as Transaction Coordinator / Analyst
    participant GW as MCP Gateway (stdio / /v1/sse)
    participant RAG as Hybrid RAG (pgvector)
    participant HEU as Deterministic Heuristics & FEMA
    participant LLM as 3-Tier Reasoner Cascade
    participant GRD as GuardrailEngine & HMAC Signer
    participant DB as SQLite WAL Ledger (real_ledger.db)

    TC->>GW: 0. audit_property_deal(deal_id, idempotency_key)
    GW->>GW: 1. Verify MCP_API_KEY (hmac.compare_digest) & <= 10MB body
    GW->>DB: 2. Check idempotency_key (MVCC Read-Bypass, no FileLock)
    alt 2a. Cached valid plan within 300s TTL
        DB-->>GW: 2b. Return cached signed DealBriefPlan
        GW-->>TC: 2c. Cached DealBriefPlan
    else 3. New evaluation
        GW->>RAG: 3a. Hybrid query (cosine + tsvector RRF) for Disclosures/Inspections/HOA
        RAG-->>GW: 3b. Grounded citations (< 4,000 tokens)
        GW->>HEU: 4a. Run Cap Rate, CoC, PITI+HOA, Roof/Water/HOA rules, FEMA AE/VE
        HEU-->>GW: 4b. Deterministic metrics & Risk Score flags
        GW->>LLM: 5a. Primary Gemini 3.8 Flash High (responseSchema, thinkingBudget=2048)
        alt 5b. Gemini success
            LLM-->>GW: 5c. Structured DealAction proposals
        else 5d. Timeout / 429 / 503 / Validation / RAM >= 1750MB
            LLM->>LLM: 5e. Cascade to OpenRouter (strip <think>) -> Offline Heuristics
            LLM-->>GW: 5f. Fallback DealAction proposals
        end
        GW->>GRD: 6. Validate ActionType Enum & Risk >= 3 Rollbacks
        GRD->>GRD: 7. Unconditionally overwrite crm_sync_payload, broker_escalation_notice, rollback (PII masked)
        GRD->>GRD: 8. Seal canonical JSON with HMAC-SHA256 (TTL <= 300s)
        GRD->>DB: 9. asyncio.to_thread(FileLock write) -> real_ledger.db + audit_logs/*.jsonl
        GRD-->>TC: 10. Signed DealBriefPlan (quarantined=True if Risk >= 3 missing rollback or Risk 4 HITL)
    end
```

---

## 4. Deal Audit Lifecycle State Machine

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

---

## 5. Decoupled Subsystem Boundaries

| Subsystem | Package Path | Responsibility | Isolation Invariant |
|---|---|---|---|
| **Config** | `config.py` | `pydantic-settings` loader | Fail-closed `RuntimeError` in production if secrets missing. |
| **Models** | `models/` | Strict Pydantic v2 contracts | `extra="forbid", frozen=True`; NFKC normalization. |
| **RAG** | `rag/` | PostgreSQL 16 + `pgvector` hybrid search | Bounded chunks ($< 4,000$ tokens/batch); citation metadata. |
| **Heuristics** | `heuristics/` | Offline underwriting, contradictions, FEMA | Raises `CatalogNotFoundError` on missing catalog; zero silent defaults. |
| **Reasoner** | `reasoner/` | Gemini + OpenRouter + prompt compiler | `<untrusted_telemetry_data>` tags; `maxOutputTokens=8192`; cost circuit breaker. |
| **Guardrails** | `guardrails/` | Risk scoring, quarantine, PII masking, HMAC | Unconditional deterministic payload overwriting; `ActionType` allowlist. |
| **Ledger** | `ledger/` | SQLite WAL + JSONL rotation | Write-only per-op `FileLock` via `asyncio.to_thread()`; MVCC read-bypass. |
| **MCP** | `mcp/` | `stdio` & FastAPI `/v1/sse` transports | Dual-layer 10MB guard; `SIGTERM` stream drainage + `TRUNCATE` checkpoint. |

---

## 6. Multi-Cloud Deployment Portability (AWS, Azure, Google Cloud)

The system packages as a single non-root `python:3.13-slim` container (`sentinel:sentinel`, UID `10001`, $< 75\text{ MB}$ image, `2048MB` RAM hard cap):

| Cloud Target | Compute Runtime | Managed `pgvector` | Ledger Durability |
|---|---|---|---|
| **AWS** | ECS / Fargate (`2048MB` task memory) | Amazon RDS for PostgreSQL 16 (`pgvector`) | EFS volume mount for `data/real_ledger.db` + S3 archive for `audit_logs/` |
| **Microsoft Azure** | Azure Container Apps / AKS (`2Gi` limit) | Azure Database for PostgreSQL Flexible Server | Azure Files mount for `data/real_ledger.db` + Blob Storage archive |
| **Google Cloud** | Cloud Run (`--memory 2Gi`) | Cloud SQL for PostgreSQL 16 (`pgvector`) | Cloud Storage FUSE / Filestore mount + GCS audit log sink |
