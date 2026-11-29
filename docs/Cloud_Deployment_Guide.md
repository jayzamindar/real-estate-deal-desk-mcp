# Multi-Cloud Production Deployment Guide (`docs/Cloud_Deployment_Guide.md`)

> **Target Service:** `real-estate-deal-desk-mcp` (`real_estate_deal_desk_mcp`)  
> **Container Image:** Non-root `python:3.13-slim` (`sentinel:sentinel`, UID/GID `10001`, Port `8080`, Hard Ceiling `2048MB` RAM)  
> **Supported Clouds:** AWS (ECS/Fargate), Microsoft Azure (Container Apps / AKS), Google Cloud (Cloud Run)

---

## 1. Portable Container Architecture & Prerequisites

All cloud targets run the exact same multi-stage OCI image built from [`Dockerfile`](../Dockerfile):

- **Non-Root Execution:** `USER 10001:10001` (`sentinel:sentinel`).
- **Entrypoint:** `real-estate-deal-desk-mcp serve-sse --host 0.0.0.0 --port 8080`
- **Health & Readiness Probes:**
  - Liveness: `GET /health` (or `GET /v1/health`) — returns HTTP `200` `{"status": "ok", "environment": "production"}`.
  - Readiness: `GET /ready` (or `GET /v1/ready`) — returns HTTP `200` when active, or HTTP `503` `{"status": "draining", ...}` during `SIGTERM`/`SIGINT` SSE stream drainage and `PRAGMA wal_checkpoint(TRUNCATE);`.
- **Managed Persistence:**
  - **Hybrid RAG Store (`DATABASE_URL`):** Managed PostgreSQL 16 with `pgvector` extension (`CREATE EXTENSION IF NOT EXISTS vector;`). See [`docs/EPHEMERAL_LEDGER_AND_PGVECTOR_GUIDE.md`](EPHEMERAL_LEDGER_AND_PGVECTOR_GUIDE.md) for schema and volume sizing.
  - **Audit Ledger & JSONL Logs:** Persistent POSIX volume mounted at `/app/data` (`DB_PATH=/app/data/real_ledger.db`) and `/app/audit_logs` (`AUDIT_LOG_DIR=/app/audit_logs`).

### Required Environment Variables & Secrets

| Variable | Type | Purpose | Production Enforcement |
|---|---|---|---|
| `ENVIRONMENT` | Env | Runtime mode (`production`) | Triggers fail-closed secret validation |
| `REQUIRE_AUTH` | Env | Enforce API key auth (`true`) | Requires `MCP_API_KEY` |
| `PORT` | Env | HTTP/SSE listener port (`8080`) | Exposed container port |
| `DB_PATH` | Env | SQLite WAL ledger path (`/app/data/real_ledger.db`) | Mounted persistent volume |
| `AUDIT_LOG_DIR` | Env | Daily JSONL directory (`/app/audit_logs`) | Mounted persistent volume |
| `GEMINI_MODEL_NAME` | Env | Primary model ID (`gemini-3.8-flash-high`) | Never hardcoded in client |
| `PLAN_SIGNING_SECRET` | Secret | HMAC-SHA256 plan sealing key | **Fail-closed `RuntimeError` if missing/default** |
| `MCP_API_KEY` | Secret | Timing-safe HTTP/SSE Bearer/`X-API-Key` token | **Fail-closed HTTP `401` if missing/default** |
| `REAL_ESTATE_DEAL_DESK_MCP_WEBHOOK_SECRET` | Secret | Outbound webhook HMAC-SHA256 secret | **Fail-closed `RuntimeError` if missing/default** |
| `GEMINI_API_KEY` | Secret | Google Gemini API key | Primary LLM engine |
| `DATABASE_URL` | Secret | PostgreSQL 16 + `pgvector` DSN | Hybrid RAG store |

---

## 2. Build & Push the Portable Container Image

```bash
docker build -t real-estate-deal-desk-mcp:v1.0.0 .
```

Verify local production compose parity before cloud push:

```bash
docker compose -f docker-compose.prod.yml config -q
```

---

## 3. Cloud Target 1: AWS (ECS / Fargate)

Manifest: [`deploy/aws-ecs-task-def.json`](../deploy/aws-ecs-task-def.json)

### 3.1 Infrastructure & Secret Bindings
- **Compute:** ECS Fargate (`cpu: "1024"`, `memory: "2048"`, `networkMode: "awsvpc"`).
- **Database:** Amazon RDS for PostgreSQL 16 (`pgvector` enabled) inside private subnets.
- **Persistent Storage:** Amazon EFS with `transitEncryption: "ENABLED"`, mounted to `/app/data` (`rootDirectory: "/data"`) and `/app/audit_logs` (`rootDirectory: "/audit_logs"`), owned by UID/GID `10001`.
- **Secrets Manager:** Store `PLAN_SIGNING_SECRET`, `MCP_API_KEY`, `REAL_ESTATE_DEAL_DESK_MCP_WEBHOOK_SECRET`, `GEMINI_API_KEY`, and `DATABASE_URL` in AWS Secrets Manager and substitute `${ARN_*}` placeholders in [`deploy/aws-ecs-task-def.json`](../deploy/aws-ecs-task-def.json).

### 3.2 Least-Privilege IAM Roles
1. **ECS Task Execution Role (`executionRoleArn`):**
   - `ecr:GetAuthorizationToken`, `ecr:BatchCheckLayerAvailability`, `ecr:GetDownloadUrlForLayer`, `ecr:BatchGetImage` (scoped to the repository ECR ARN).
   - `logs:CreateLogStream`, `logs:PutLogEvents` (scoped to `/ecs/real-estate-deal-desk-mcp:*`).
   - `secretsmanager:GetSecretValue` (scoped strictly to the 5 secret ARNs above).
2. **ECS Task Role (`taskRoleArn`):**
   - `elasticfilesystem:ClientMount`, `elasticfilesystem:ClientWrite` (scoped to `${AWS_EFS_FILE_SYSTEM_ID}` with `aws:SecureTransport: true`).
   - Zero wildcard (`*`) permissions; no IAM write or Secrets Manager list permissions at runtime.

### 3.3 Deploy via Script
```bash
export CLOUD_REGION="us-east-1"
export CONTAINER_IMAGE="<account-id>.dkr.ecr.us-east-1.amazonaws.com/real-estate-deal-desk-mcp:v1.0.0"
./deploy/real-estate-deal-desk-mcp-deploy.sh --target aws --dry-run
./deploy/real-estate-deal-desk-mcp-deploy.sh --target aws --image "${CONTAINER_IMAGE}" --region "${CLOUD_REGION}"
```

---

## 4. Cloud Target 2: Microsoft Azure (Container Apps / AKS)

Manifest: [`deploy/azure-container-app.yaml`](../deploy/azure-container-app.yaml)

### 4.1 Infrastructure & Secret Bindings
- **Compute:** Azure Container Apps (`cpu: 1.0`, `memory: 2048Mi`, `minReplicas: 1`, `maxReplicas: 5`, `runAsUser: 10001`, `runAsNonRoot: true`). For AKS deployments, apply the same container image, `securityContext`, `2048Mi` memory limit, and `/health` + `/ready` HTTP probes.
- **Database:** Azure Database for PostgreSQL Flexible Server (PostgreSQL 16 with `pgvector` allowlisted in `azure.extensions`).
- **Persistent Storage:** Azure Files shares (`deal-desk-data` and `deal-desk-audit`) mounted at `/app/data` and `/app/audit_logs`.
- **Key Vault:** Store all 5 secrets in Azure Key Vault and reference them via `keyVaultUrl` with `identity: system` in [`deploy/azure-container-app.yaml`](../deploy/azure-container-app.yaml).

### 4.2 Least-Privilege Managed Identity (RBAC)
- Enable a **System-Assigned Managed Identity** on the Container App / AKS Pod Identity.
- Grant `Key Vault Secrets User` scoped strictly to the target Key Vault (no `Key Vault Administrator` or `Contributor`).
- Grant `AcrPull` scoped strictly to the Azure Container Registry.

### 4.3 Deploy via Script
```bash
export AZURE_RESOURCE_GROUP="deal-desk-rg"
export CONTAINER_IMAGE="<registry>.azurecr.io/real-estate-deal-desk-mcp:v1.0.0"
./deploy/real-estate-deal-desk-mcp-deploy.sh --target azure --dry-run
./deploy/real-estate-deal-desk-mcp-deploy.sh --target azure --image "${CONTAINER_IMAGE}" --region "eastus"
```

---

## 5. Cloud Target 3: Google Cloud (Cloud Run)

Manifest: [`deploy/gcp-cloud-run.yaml`](../deploy/gcp-cloud-run.yaml)

### 5.1 Infrastructure & Secret Bindings
- **Compute:** Cloud Run Gen2 (`run.googleapis.com/execution-environment: gen2`, `cpu: "1000m"`, `memory: "2048Mi"`, `minScale: "1"`, `maxScale: "5"`, `containerConcurrency: 80`, `timeoutSeconds: 300`).
- **Database:** Cloud SQL for PostgreSQL 16 (`pgvector` enabled) via Private Service Connect / Cloud SQL Auth Proxy.
- **Persistent Storage:** GCS FUSE (`gcsfuse.run.googleapis.com`) or Cloud Filestore NFS mounted to `/app/data` and `/app/audit_logs` (note: for multi-writer SQLite WAL workloads, prefer single-writer `maxScale: "1"` or Cloud Filestore POSIX locking).
- **Secret Manager:** Bind `plan-signing-secret`, `mcp-api-key`, `real-estate-deal-desk-webhook-secret`, `gemini-api-key`, and `database-url` using `secretKeyRef` (`key: latest` or pinned version).

### 5.2 Least-Privilege Service Account (`GCP_SERVICE_ACCOUNT`)
- `roles/secretmanager.secretAccessor` (scoped per secret resource, not project-wide).
- `roles/cloudsql.client` (for Cloud SQL PostgreSQL connectivity).
- `roles/storage.objectUser` (scoped to `${GCP_DATA_BUCKET}` and `${GCP_AUDIT_BUCKET}`).
- `roles/artifactregistry.reader` (for pulling the container image).

### 5.3 Deploy via Script
```bash
export CLOUD_REGION="us-central1"
export CONTAINER_IMAGE="us-central1-docker.pkg.dev/<project>/deal-desk/real-estate-deal-desk-mcp:v1.0.0"
./deploy/real-estate-deal-desk-mcp-deploy.sh --target gcp --dry-run
./deploy/real-estate-deal-desk-mcp-deploy.sh --target gcp --image "${CONTAINER_IMAGE}" --region "${CLOUD_REGION}"
```

---

## 6. GitHub Actions OIDC CI/CD Pipeline

The repository quality and security gate is defined in [`.github/workflows/ci.yml`](../.github/workflows/ci.yml), which enforces:
- `requirements.lock` pinned dependency verification.
- `ruff check src/ tests/` and `ruff format --check src/ tests/`.
- `mypy src/` strict static typing.
- `pytest` with `--cov-fail-under=90` and `pytest-timeout` (`15s`).
- `pip-audit --strict --desc`, PEP 639 license compliance, and scoped secret scanning.

For automated production promotion on tagged releases (`v*`), configure **OpenID Connect (OIDC)** federation with zero long-lived cloud credentials:
- **AWS:** `aws-actions/configure-aws-credentials@v4` assuming a GitHub OIDC IAM role restricted to `repo:<org>/real-estate-deal-desk-mcp:ref:refs/tags/v*`.
- **Azure:** `azure/login@v2` using a Federated Identity Credential on the target App Registration.
- **GCP:** `google-github-actions/auth@v2` using Workload Identity Federation (`workload_identity_provider` + `service_account`).

---

## 7. Rollback Runbooks

If `/ready` returns HTTP `503`, error budget breaches occur, or post-deploy smoke checks fail:

### 7.1 AWS ECS / Fargate Rollback
```bash
aws ecs update-service \
  --region "${CLOUD_REGION}" \
  --cluster "${AWS_ECS_CLUSTER:-deal-desk-cluster}" \
  --service "${AWS_ECS_SERVICE:-real-estate-deal-desk-mcp}" \
  --task-definition "real-estate-deal-desk-mcp:<PREVIOUS_REVISION>" \
  --force-new-deployment
```

### 7.2 Azure Container Apps Rollback
```bash
az containerapp revision list \
  --name real-estate-deal-desk-mcp \
  --resource-group "${AZURE_RESOURCE_GROUP:-deal-desk-rg}" -o table

az containerapp traffic set \
  --name real-estate-deal-desk-mcp \
  --resource-group "${AZURE_RESOURCE_GROUP:-deal-desk-rg}" \
  --revision-weight "<PREVIOUS_REVISION>=100"
```

### 7.3 Google Cloud Run Rollback
```bash
gcloud run revisions list \
  --service real-estate-deal-desk-mcp \
  --region "${CLOUD_REGION}"

gcloud run services update-traffic real-estate-deal-desk-mcp \
  --region "${CLOUD_REGION}" \
  --to-revisions "<PREVIOUS_REVISION>=100"
```

### 7.4 Post-Rollback Verification
1. Confirm `GET /health` and `GET /ready` both return HTTP `200`.
2. Verify SQLite WAL integrity (`PRAGMA wal_checkpoint(PASSIVE);`) and ensure no `*.db-wal` growth > `50MB`.
3. Inspect OpenTelemetry error counters (`dealdesk.operation.errors`) and structured logs via [`docs/MONITORING_AND_OBSERVABILITY.md`](MONITORING_AND_OBSERVABILITY.md).
