# Ephemeral Ledger & Managed `pgvector` Architecture Guide

**Project:** `real-estate-deal-desk-mcp`  
**Scope:** Multi-Cloud Container Persistence (AWS ECS/Fargate, Azure Container Apps, Google Cloud Run)  
**Target Runtime:** Non-root container (`UID/GID 10001`, `2048Mi` RAM ceiling)

---

## 1. Ephemeral Container Filesystem Risks

Serverless and managed container runtimes provision an ephemeral root filesystem per task/revision instance. Any data written to local container paths (`/app/data`, `/app/audit_logs`) without an external persistent volume mount is permanently lost on:
- Task/container restart or OOM/health-probe replacement
- Scale-to-zero or horizontal revision rollouts
- Spot/preemptible compute reclamation

In `real-estate-deal-desk-mcp`, two local state paths are affected if left unmounted:
1. **`DB_PATH` (`/app/data/real_ledger.db`)**: SQLite database operating in WAL mode (`PRAGMA journal_mode=WAL;`) with `PRAGMA busy_timeout = 5000;` and write-only `filelock.FileLock` isolation via `AuditLedgerStore`.
2. **`AUDIT_LOG_DIR` (`/app/audit_logs`)**: Daily rotated UTF-8 JSONL audit logs (`audit-YYYY-MM-DD.jsonl`, 50MB per-file cap, 30-day retention, 500MB total cap).

Additionally, SQLite WAL files (`real_ledger.db-wal` and `real_ledger.db-shm`) rely on POSIX byte-range/shared-memory semantics and single-writer durability. Mounting SQLite over object-storage FUSE layers (such as GCS FUSE) requires careful concurrency and checkpoint management.

---

## 2. Cloud-Specific Persistent Volume Mounts

Each cloud manifest under `deploy/` mounts `/app/data` and `/app/audit_logs` with `UID 10001:10001` write permissions:

| Cloud Target | Manifest | Persistent Storage | Notes & Best Practices |
|---|---|---|---|
| **AWS ECS/Fargate** | [`deploy/aws-ecs-task-def.json`](../deploy/aws-ecs-task-def.json) | **Amazon EFS** (`efsVolumeConfiguration`, `transitEncryption: ENABLED`) | Set EFS Access Point POSIX user/group to `10001:10001` so the `sentinel` user can write `/data` and `/audit_logs`. Supports POSIX file locking for `filelock` and SQLite WAL. |
| **Azure Container Apps** | [`deploy/azure-container-app.yaml`](../deploy/azure-container-app.yaml) | **Azure Files** (`storageType: AzureFile`) | Mount SMB/NFS Azure File shares into `/app/data` and `/app/audit_logs`. Prefer **Azure Files NFSv4.1** for SQLite WAL workloads to preserve POSIX lock semantics, and pin `minReplicas: 1`, `maxReplicas: 1` if sharing a single SQLite file across instances. |
| **Google Cloud Run** | [`deploy/gcp-cloud-run.yaml`](../deploy/gcp-cloud-run.yaml) | **Cloud Storage (GCS FUSE)** or **Cloud Filestore (NFS)** | Cloud Run gen2 supports `gcsfuse.run.googleapis.com` for `/app/audit_logs` (append/rotate JSONL) and **Cloud Filestore** (NFS) when multi-instance POSIX locking is needed for `/app/data/real_ledger.db`. If using GCS FUSE for `/app/data`, keep `maxScale: "1"` to avoid split-brain SQLite writes. |

---

## 3. SQLite WAL Checkpointing & JSONL Backup Sync

To bound WAL growth and ensure durable off-node auditability:
1. **Periodic & Shutdown Checkpointing:** `AuditLedgerStore` executes periodic `PRAGMA wal_checkpoint(PASSIVE);` and enforces `PRAGMA wal_checkpoint(TRUNCATE);` whenever the WAL file exceeds `WAL_CHECKPOINT_THRESHOLD_MB` (default `50` MB) or during graceful `SIGTERM`/`SIGINT` shutdown in `server_sse.py`.
2. **Automated JSONL Rotation & Retention:** Daily `audit-YYYY-MM-DD.jsonl` files rotate at `AUDIT_LOG_MAX_FILE_MB` (`50` MB) and prune automatically at `AUDIT_LOG_MAX_RETENTION_DAYS` (`30` days) / `AUDIT_LOG_MAX_SIZE_MB` (`500` MB).
3. **Periodic Object-Storage Backup Sync:** For compliance archival, pair the persistent volume with a scheduled sidecar or cloud-native sync job to replicate rotated `audit-*.jsonl` files and consistent SQLite snapshots (`sqlite3 /app/data/real_ledger.db ".backup '/tmp/real_ledger.bak'"`) to:
   - **AWS:** Amazon S3 (`aws s3 sync /mnt/efs/audit_logs s3://<bucket>/audit_logs --sse aws:kms`)
   - **Azure:** Azure Blob Storage (`azcopy sync`)
   - **GCP:** Google Cloud Storage (`gcloud storage rsync`)

---

## 4. Managed PostgreSQL 16 + `pgvector` Connectivity (`DATABASE_URL`)

For Hybrid RAG (`HybridRAGStore` in `src/real_estate_deal_desk_mcp/rag/`), local development uses `pgvector/pgvector:pg16` in `docker-compose.yml` and `docker-compose.prod.yml`. In production cloud deployments, set `DATABASE_URL` via your cloud secret manager to a managed PostgreSQL 16 instance with the `vector` extension enabled:

```sql
CREATE EXTENSION IF NOT EXISTS vector;
```

### Managed Provider Reference
- **AWS RDS for PostgreSQL 16:** Enable `pgvector` (`CREATE EXTENSION vector;`), enforce TLS (`?sslmode=require`), and store the connection string in AWS Secrets Manager (`ARN_DATABASE_URL` in `aws-ecs-task-def.json`).
- **Azure Database for PostgreSQL – Flexible Server (v16):** Allowlist `VECTOR` in `azure.extensions` server parameters, enforce TLS (`?sslmode=require`), and reference the secret from Azure Key Vault (`KV_URI_DATABASE_URL` in `azure-container-app.yaml`).
- **Google Cloud SQL for PostgreSQL 16:** Cloud SQL supports `pgvector` natively (`CREATE EXTENSION vector;`). Connect via Cloud SQL Auth Proxy or Private Service Connect with `?sslmode=require` and store the DSN in Secret Manager (`database-url` in `gcp-cloud-run.yaml`).

### Connection String Format
```text
postgresql://<user>:<password>@<managed-pg-host>:5432/<db_name>?sslmode=require
```
Never commit credentials to manifests or `.env` files; inject `DATABASE_URL`, `PLAN_SIGNING_SECRET`, `MCP_API_KEY`, `REAL_ESTATE_DEAL_DESK_MCP_WEBHOOK_SECRET`, and `GEMINI_API_KEY` exclusively through secret manager references.

---

## 5. SecOps Advisory: Query Parameter API Key Logging & Redaction

- **Prefer Header Authentication:** In production (`ENVIRONMENT=production`, `REQUIRE_AUTH=true`), always authenticate SSE and JSON-RPC requests using `Authorization: Bearer <key>` or `X-API-Key: <key>` headers rather than `?apiKey=<key>` query parameters. Reverse proxies, CDNs, and cloud load balancers (AWS ALB, Azure Front Door, Google Cloud Load Balancing) frequently log full request URIs—including query strings—in plaintext access logs.
- **Application-Layer Redaction:** When `?apiKey=` is used by legacy SSE clients, `SensitiveQueryParamFilter` (`src/real_estate_deal_desk_mcp/observability.py`) is attached to both `real_estate_deal_desk_mcp` and `uvicorn.access` loggers to scrub `?apiKey=...` to `?apiKey=***` before log emission. Ensure upstream ingress/WAF access logs also strip or mask `apiKey` query parameters.
