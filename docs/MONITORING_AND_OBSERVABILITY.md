# Monitoring & Observability Manual (`docs/MONITORING_AND_OBSERVABILITY.md`)

> **Service:** `real-estate-deal-desk-mcp` (`real_estate_deal_desk_mcp`)  
> **Instrumentation:** OpenTelemetry (`TelemetryManager`, `trace_span`) + Structured `stderr` Logging (`SensitiveQueryParamFilter`)  
> **Source Module:** [`src/real_estate_deal_desk_mcp/observability.py`](../src/real_estate_deal_desk_mcp/observability.py)

---

## 1. The Four Golden Signals & OpenTelemetry Instrumentation

`TelemetryManager` initializes a dedicated `TracerProvider` and `MeterProvider` with deterministic `.shutdown()` teardown during FastAPI lifespan exit in [`src/real_estate_deal_desk_mcp/mcp/server_sse.py`](../src/real_estate_deal_desk_mcp/mcp/server_sse.py).

### 1.1 Implemented OpenTelemetry Instruments (`observability.py`)

| Instrument Name | OTel Type | Unit | Golden Signal | Purpose |
|---|---|---|---|---|
| `dealdesk.operation.calls` | Counter | `1` | Traffic | Total critical operations executed via `trace_span()` |
| `dealdesk.operation.errors` | Counter | `1` | Errors | Total exceptions recorded inside `trace_span()` |
| `dealdesk.operation.latency_ms` | Histogram | `ms` | Latency | End-to-end operation duration in milliseconds |
| `dealdesk.mcp.requests` | Counter | `1` | Traffic | Total MCP JSON-RPC requests handled |
| `dealdesk.rag.searches` | Counter | `1` | Traffic | Total Hybrid RAG (`pgvector` + RRF) searches executed |
| `dealdesk.heuristics.evaluations` | Counter | `1` | Traffic | Total deterministic underwriting/FEMA/contradiction evaluations |
| `dealdesk.guardrails.quarantines` | Counter | `1` | Errors / Safety | Total actions quarantined (`quarantined=True`) by `GuardrailEngine` |
| `dealdesk.guardrails.plans_signed` | Counter | `1` | Traffic | Total deal brief plans sealed with HMAC-SHA256 |
| `dealdesk.ledger.writes` | Counter | `1` | Saturation | Total SQLite WAL + JSONL audit ledger write mutations |

### 1.2 Log Hygiene & Secret Redaction
- `configure_logging()` writes structured logs to `sys.stderr` (preserving `stdout` exclusively for `stdio` JSON-RPC 2.0 framing).
- `SensitiveQueryParamFilter` is attached to both `real_estate_deal_desk_mcp` and `uvicorn.access` loggers to redact `?apiKey=...` to `?apiKey=***` before log emission.

---

## 2. Infrastructure & Container Health Thresholds

| Metric / Resource | Warning Threshold | Critical Threshold | Automated / SRE Action |
|---|---|---|---|
| **CPU Utilization** | `> 80%` (5m avg) | `> 95%` (2m avg) | Scale replicas (ECS/ACA/Cloud Run) up to `maxReplicas: 5` |
| **Container Memory** | `>= 1750 MB` (`ram_watchdog_mb`) | `>= 2048 MB` (`ram_ceiling_mb`) | At `1750 MB`, drop active LLM reasoning round and cascade to Secondary/Tertiary |
| **SQLite WAL Size** | `> 35 MB` | `> 50 MB` (`wal_checkpoint_threshold_mb`) | Trigger `PRAGMA wal_checkpoint(TRUNCATE);` and verify no stuck read transactions |
| **Audit JSONL Dir (`audit_logs/`)** | `> 400 MB` | `> 500 MB` (`audit_log_max_size_mb`) or age `> 30 days` | Trigger retention pruning (`audit_log_max_retention_days=30`, `50 MB` daily file cap) |
| **Liveness / Readiness** | 1 failed `/ready` probe | 3 consecutive `/health` failures | Container restart; `/ready` returns HTTP `503` during `SIGTERM` SSE drainage |

---

## 3. API & MCP Transport Telemetry

| Signal | Target / SLO | Alert Threshold | Investigation Runbook |
|---|---|---|---|
| **Heuristics Latency (p95 / p99)** | `< 500 ms` | `> 500 ms` for 5m | Inspect SQLite `FileLock` contention (`filelock_timeout_sec=10.0`) & `pgvector` query plans |
| **Gemini Reasoning Latency (p95 / p99)** | `< 3500 ms` | `> 3500 ms` for 5m | Check upstream Gemini API latency and `thinkingBudget=2048` utilization |
| **HTTP 4xx/5xx Error Rate** | `< 0.1%` error budget | `>= 0.1%` over 5m | Inspect `dealdesk.operation.errors` and `stderr` exception traces |
| **HTTP 413 Payload Too Large** | `0` breaches | `>= 1` breach (`> 10,485,760` bytes) | Identify client sending oversized deal packets; verify `MaxBodySizeMiddleware` |
| **HTTP 401 Auth Failure Spike** | `< 1/min` | `> 5` failures/minute | Potential credential stuffing or brute-force attack; block source IP at WAF/ingress |
| **Active SSE Streams** | `<= 80` per instance | Sustained `> 65` per instance | Track `app.state.active_sse_streams`; verify horizontal autoscaling and `SIGTERM` drain |

---

## 4. AI & Model Governance Telemetry

1. **Token & Cost Circuit Breakers (`config.py`):**
   - Monitor prompt tokens, output tokens (hard-capped at `max_output_tokens=8192`), and `gemini_thinking_budget=2048`.
   - Alert when session token usage approaches `max_session_token_budget=500000` or daily spend approaches `daily_api_cost_limit_usd=10.00`.
2. **Schema & Rate-Limit Health:**
   - Alert if `responseSchema` validation failure rate exceeds `0.5%`.
   - Track Gemini HTTP `429`/`503` responses and 3-attempt exponential backoff + jitter delays.
3. **3-Tier Fallback Cascade Rate:**
   - Track transitions: Primary Gemini $\to$ Secondary OpenRouter (`qwen/qwen-2.5-coder-32b-instruct`) $\to$ Tertiary `DeterministicHeuristicsEngine`.
   - Alert if fallback cascade rate exceeds `2.0%` over a 15-minute window.
4. **Guardrail & Catalog Governance:**
   - Monitor `dealdesk.guardrails.quarantines` (`quarantined=True` rate) for `INVALID_ACTION_ENUM_TYPE` or `MISSING_MANDATORY_ROLLBACK` spikes.
   - Alert immediately on any `CatalogNotFoundError` (indicates missing or corrupt `config/underwriting_thresholds.json` forcing offline heuristics fallback).

---

## 5. Security, Audit Integrity & Alert Routing

### 5.1 Security & Tamper-Evidence Alerts
- **HMAC-SHA256 Verification Failures (Severity: P1 / Critical):** Alert immediately on **any** `plan_signature` or webhook HMAC verification failure (`hmac.compare_digest()` mismatch) or anti-replay TTL (`> 300s`) / `plan_id` replay rejection as a potential tampering or replay incident.
- **Prompt-Injection Sanitization Triggers (Severity: P2 / High):** Alert on suspicious `<untrusted_telemetry_data>` delimiter escape attempts or unexpected `ActionType` Enum synthesis attempts.

### 5.2 Multi-Cloud Alert Routing Integrations
- **OpenTelemetry OTLP Collector:** Export traces and metrics over OTLP/gRPC or OTLP/HTTP to your observability backend (Grafana Tempo/Mimir, Datadog, or Honeycomb).
- **AWS CloudWatch Alarms:** Route `/ecs/real-estate-deal-desk-mcp` metric filters (HTTP 401/413, HMAC failures, `CatalogNotFoundError`, memory `>= 85%`) to SNS topics.
- **Azure Monitor:** Configure Log Analytics Workspace alerts on Container Apps `MemoryWorkingSetBytes` (`>= 1750 MiB`), HTTP `401`/`413`/`5xx` diagnostic logs, and Action Groups.
- **Google Cloud Monitoring:** Configure Cloud Run alerting policies on `run.googleapis.com/container/memory/utilizations` (`>= 0.85`), `request_latencies`, and Cloud Logging log-based metrics.
- **Incident Chat & On-Call:** Route P1/P2 alerts from SNS / Azure Action Groups / GCP Notification Channels to **PagerDuty** (immediate page for P1 HMAC failures or `/ready` outage) and **Slack** (`#deal-desk-sre-alerts` for P2 warnings).
