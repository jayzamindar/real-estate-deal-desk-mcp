# Manual Testing & Demo Runbook (`real-estate-deal-desk-mcp`)

**Audience:** Engineers, Security Auditors, QA/SREs, and Technical Interviewers  
**Scope:** End-to-end manual verification of the offline deterministic CLI, Underwriting Math rejection, Hybrid RAG (`PostgreSQL 16 + pgvector`) + SQLite WAL ledger, authenticated `/v1/sse` + `/v1/messages` HTTP gateway (including `401` and `413` security guardrails), and `stdio` JSON-RPC 2.0 MCP transport.

> **Offline-First Guarantee:** All 5 tests below run 100% deterministically without external LLM API keys (`GEMINI_API_KEY` / `OPENROUTER_API_KEY` optional). When AI keys are omitted or an API outage occurs, `DeterministicHeuristicsEngine` executes offline with identical `GuardrailEngine` enforcement.

---

## Prerequisites

Ensure the Python 3.13+ virtual environment is active and editable-installed:

**POSIX (`bash` / `zsh`):**
```bash
python3.13 -m venv .venv && source .venv/bin/activate
cp -n .env.example .env
pip install -e ".[dev]"
real-estate-deal-desk-mcp --version
```

**Windows (`PowerShell`):**
```powershell
py -3.13 -m venv .venv; .\.venv\Scripts\Activate.ps1
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
pip install -e ".[dev]"
real-estate-deal-desk-mcp --version
```

---

## End-to-End RAG + MCP Live Data Walkthrough (Step-by-Step)

This self-contained 4-step runbook exercises the full MCP JSON-RPC 2.0 + Hybrid RAG + Deterministic Guardrail + SQLite WAL Ledger pipeline using a concrete multi-document real estate deal (`DEAL-RAG-2026-001`):

- **Seller Disclosure (`seller_disclosure`):** Claims *"No roof leaks or water intrusion"* (`water_intrusion_reported: false`, `roof_age_years: 4.0`).
- **Home Inspection (`home_inspection`):** Reports on Page 14 *"Active attic water staining and 18-year-old curling shingles"* (`water_intrusion_found: true`, `estimated_roof_age_years: 18.0`, 14-year delta `> 3.0` yr threshold).
- **HOA Bylaws (`hoa_bylaws`):** States *"Minimum 12-month lease term; short-term rentals prohibited"* (`short_term_rental_ban: true` on an `investment` deal).

> **Identifier Normalization Note:** `DealPacket` normalizes `deal_id` with Unicode NFKC + `.strip().casefold()`, so `"DEAL-RAG-2026-001"` is indexed and returned as `"deal-rag-2026-001"`.

### Step A — Start the MCP SSE Server (and optional PostgreSQL 16 + `pgvector` container)

Start the authenticated `/v1/sse` + `/v1/messages` server locally (or launch the full stack with `docker compose up -d` if you want the `PostgreSQL 16 + pgvector` container running alongside it):

**Windows (`PowerShell`):**
```powershell
# Optional: start PostgreSQL 16 + pgvector + containerized MCP server
# docker compose up -d

$env:REQUIRE_AUTH = "true"
$env:MCP_API_KEY = "demo-mcp-secret-key"
$env:PLAN_SIGNING_SECRET = "local-demo-secret"
real-estate-deal-desk-mcp serve-sse --host 127.0.0.1 --port 8080
```

**macOS / Linux (`bash` / `zsh`):**
```bash
# Optional: start PostgreSQL 16 + pgvector + containerized MCP server
# docker compose up -d

export REQUIRE_AUTH="true"
export MCP_API_KEY="demo-mcp-secret-key"
export PLAN_SIGNING_SECRET="local-demo-secret"
real-estate-deal-desk-mcp serve-sse --host 127.0.0.1 --port 8080
```

Leave Terminal 1 running and open a **second terminal** for Steps B–D.

### Step B — Ingest Multi-Document Deal Data via MCP (`tools/call` -> `ingest_deal_packet`)

Send the multi-document `DEAL-RAG-2026-001` `DealPacket` to `POST /v1/messages` to chunk the 4 document sections (`seller_disclosure`, `home_inspection`, `hoa_bylaws`, `property_comps`) into bounded `RAGChunk` records and register the packet for audit:

**Windows (`PowerShell`):**
```powershell
$headers = @{
    "Authorization" = "Bearer demo-mcp-secret-key"
    "Content-Type"  = "application/json"
}

$ingestPayload = @'
{
  "jsonrpc": "2.0",
  "id": "walkthrough-ingest-1",
  "method": "tools/call",
  "params": {
    "name": "ingest_deal_packet",
    "arguments": {
      "deal_packet": {
        "deal_id": "DEAL-RAG-2026-001",
        "property_address": "742 Evergreen Terrace, Austin, TX 78704",
        "purchase_price": 500000.0,
        "noi": 35000.0,
        "annual_pre_tax_cash_flow": 12000.0,
        "total_cash_invested": 125000.0,
        "monthly_piti": 2400.0,
        "monthly_hoa": 200.0,
        "fema_flood_zone": "X",
        "deal_type": "investment",
        "seller_id": "seller-rag-101",
        "buyer_id": "buyer-rag-202",
        "seller_disclosure": {
          "water_intrusion_reported": false,
          "foundation_defects_reported": false,
          "roof_age_years": 4.0,
          "unpermitted_work_reported": false,
          "notes": "No roof leaks or water intrusion."
        },
        "home_inspection": {
          "water_intrusion_found": true,
          "foundation_defects_found": false,
          "estimated_roof_age_years": 18.0,
          "unpermitted_work_found": false,
          "notes": "Page 14: Active attic water staining and 18-year-old curling shingles."
        },
        "hoa_bylaws": {
          "rental_ban": false,
          "short_term_rental_ban": true,
          "special_assessment_pending": false,
          "notes": "Minimum 12-month lease term; short-term rentals prohibited."
        },
        "rent_roll": {
          "unit_1": 3200.0
        },
        "property_comps": [
          {
            "comp_address": "746 Evergreen Terrace, Austin, TX 78704",
            "sale_price": 510000.0,
            "cap_rate": 0.068,
            "distance_miles": 0.15
          }
        ]
      }
    }
  }
}
'@

Invoke-RestMethod -Uri "http://127.0.0.1:8080/v1/messages" -Method Post -Headers $headers -Body $ingestPayload | ConvertTo-Json -Depth 6
```

**macOS / Linux (`bash` / `zsh`):**
```bash
curl -s -X POST http://127.0.0.1:8080/v1/messages \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer demo-mcp-secret-key" \
  -d '{
    "jsonrpc": "2.0",
    "id": "walkthrough-ingest-1",
    "method": "tools/call",
    "params": {
      "name": "ingest_deal_packet",
      "arguments": {
        "deal_packet": {
          "deal_id": "DEAL-RAG-2026-001",
          "property_address": "742 Evergreen Terrace, Austin, TX 78704",
          "purchase_price": 500000.0,
          "noi": 35000.0,
          "annual_pre_tax_cash_flow": 12000.0,
          "total_cash_invested": 125000.0,
          "monthly_piti": 2400.0,
          "monthly_hoa": 200.0,
          "fema_flood_zone": "X",
          "deal_type": "investment",
          "seller_id": "seller-rag-101",
          "buyer_id": "buyer-rag-202",
          "seller_disclosure": {
            "water_intrusion_reported": false,
            "foundation_defects_reported": false,
            "roof_age_years": 4.0,
            "unpermitted_work_reported": false,
            "notes": "No roof leaks or water intrusion."
          },
          "home_inspection": {
            "water_intrusion_found": true,
            "foundation_defects_found": false,
            "estimated_roof_age_years": 18.0,
            "unpermitted_work_found": false,
            "notes": "Page 14: Active attic water staining and 18-year-old curling shingles."
          },
          "hoa_bylaws": {
            "rental_ban": false,
            "short_term_rental_ban": true,
            "special_assessment_pending": false,
            "notes": "Minimum 12-month lease term; short-term rentals prohibited."
          },
          "rent_roll": {
            "unit_1": 3200.0
          },
          "property_comps": [
            {
              "comp_address": "746 Evergreen Terrace, Austin, TX 78704",
              "sale_price": 510000.0,
              "cap_rate": 0.068,
              "distance_miles": 0.15
            }
          ]
        }
      }
    }
  }'
```

**Expected JSON-RPC Response (`result.content[0].text` parsed):**
```json
{
  "jsonrpc": "2.0",
  "id": "walkthrough-ingest-1",
  "result": {
    "content": [
      {
        "type": "text",
        "text": "{\"deal_id\": \"deal-rag-2026-001\", \"chunks_ingested\": 4, \"doc_types\": [\"hoa_bylaws\", \"home_inspection\", \"property_comps\", \"seller_disclosure\"], \"status\": \"ingested\"}"
      }
    ],
    "isError": false
  }
}
```

### Step C — Run Hybrid RAG + Deterministic Audit via MCP (`tools/call` -> `audit_property_deal`)

Query the ingested deal (`deal-rag-2026-001`) with `dry_run: false` so `GuardrailEngine` scores risk, applies deterministic `crm_sync_payload` / `broker_escalation_notice` / `rollback` templates, signs the plan with HMAC-SHA256, and persists the audit event:

**Windows (`PowerShell`):**
```powershell
$auditPayload = '{"jsonrpc":"2.0","id":"walkthrough-audit-2","method":"tools/call","params":{"name":"audit_property_deal","arguments":{"deal_id":"DEAL-RAG-2026-001","dry_run":false}}}'
$auditResp = Invoke-RestMethod -Uri "http://127.0.0.1:8080/v1/messages" -Method Post -Headers $headers -Body $auditPayload
$auditResp.result.content[0].text | ConvertFrom-Json | ConvertTo-Json -Depth 8
```

**macOS / Linux (`bash` / `zsh`):**
```bash
curl -s -X POST http://127.0.0.1:8080/v1/messages \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer demo-mcp-secret-key" \
  -d '{"jsonrpc":"2.0","id":"walkthrough-audit-2","method":"tools/call","params":{"name":"audit_property_deal","arguments":{"deal_id":"DEAL-RAG-2026-001","dry_run":false}}}'
```

**Expected JSON-RPC Response Highlights (`result.content[0].text` parsed):**
```json
{
  "plan_id": "<uuid-hex>",
  "deal_id": "deal-rag-2026-001",
  "issued_at": "2026-11-30T06:45:00Z",
  "expires_at": "2026-11-30T06:50:00Z",
  "engine_tier": "deterministic",
  "underwriting_metrics": {
    "cap_rate": 0.07,
    "cash_on_cash_return": 0.096,
    "monthly_carrying_cost": 2600.0,
    "passes_cap_rate": true,
    "passes_cash_on_cash": true
  },
  "actions": [
    {
      "action_type": "FLAG_DISCLOSURE_CONTRADICTION",
      "risk_score": 4,
      "rationale": "Seller disclosure omitted water intrusion found in home inspection. Roof age delta (14.0 yrs) exceeds 3.0 yr threshold. HOA bylaws prohibit rental/short-term rental for an investment deal.",
      "citations": [
        "seller_disclosure.water_intrusion",
        "home_inspection.water_intrusion",
        "seller_disclosure.roof_age",
        "home_inspection.estimated_roof_age",
        "hoa_bylaws.rental_restrictions"
      ],
      "mitigations": [
        "Issue formal disclosure cure request to seller",
        "Require licensed specialist re-inspection before closing"
      ],
      "rollback_steps": [
        "Revert CRM deal stage to PENDING_DISCLOSURE_REVIEW",
        "Notify buyer agent and escrow officer of hold release"
      ],
      "quarantined": false,
      "quarantine_reason": null
    }
  ],
  "execution_payload": {
    "crm_sync_payload": {
      "deal_id": "deal-rag-2026-001",
      "target_stage": "HOLD_DISCLOSURE_AUDIT",
      "pii_masked": true
    },
    "broker_escalation_notice": {
      "deal_id": "deal-rag-2026-001",
      "action_type": "FLAG_DISCLOSURE_CONTRADICTION",
      "risk_score": 4,
      "escalation_required": true,
      "quarantined": false
    }
  },
  "plan_digest": "<64-char sha256 hex>",
  "plan_signature": "<64-char hmac-sha256 hex>"
}
```

> **Quarantine Behavior:** Because `DeterministicHeuristicsEngine` attaches explicit `mitigations` and `rollback_steps`, `quarantined` is `false` and `crm_sync_payload.target_stage` is `"HOLD_DISCLOSURE_AUDIT"`. If an LLM-proposed Risk `>= 3` action omits mitigations/rollback (`MISSING_MANDATORY_ROLLBACK`) or proposes an unallowlisted action (`INVALID_ACTION_ENUM_TYPE`), `GuardrailEngine` sets `quarantined: true` and routes `target_stage` to `"QUARANTINED_MANUAL_REVIEW"`.

### Step D — Verify Audit Persistence & Ledger Summary (`tools/call` -> `get_deal_audit_summary` & `resources/read`)

Confirm the deal audit event is recorded in both the cumulative MCP ledger summary (`get_deal_audit_summary` and `dealdesk://audit/ledger`) and on disk in `data/real_ledger.db` (SQLite WAL) and `audit_logs/` (JSONL):

**Windows (`PowerShell`):**
```powershell
# 1. MCP tools/call -> get_deal_audit_summary
$summaryPayload = '{"jsonrpc":"2.0","id":"walkthrough-summary-3","method":"tools/call","params":{"name":"get_deal_audit_summary","arguments":{}}}'
(Invoke-RestMethod -Uri "http://127.0.0.1:8080/v1/messages" -Method Post -Headers $headers -Body $summaryPayload).result.content[0].text

# 2. MCP resources/read -> dealdesk://audit/ledger
$resourcePayload = '{"jsonrpc":"2.0","id":"walkthrough-resource-4","method":"resources/read","params":{"uri":"dealdesk://audit/ledger"}}'
(Invoke-RestMethod -Uri "http://127.0.0.1:8080/v1/messages" -Method Post -Headers $headers -Body $resourcePayload).result.contents[0].text

# 3. Verify SQLite WAL ledger & JSONL logs on disk
python -c "import sqlite3; c=sqlite3.connect('data/real_ledger.db'); print(c.execute('SELECT deal_id, action_type, risk_score, quarantined FROM audit_events WHERE deal_id = \"deal-rag-2026-001\"').fetchall())"
Get-ChildItem audit_logs/
```

**macOS / Linux (`bash` / `zsh`):**
```bash
# 1. MCP tools/call -> get_deal_audit_summary
curl -s -X POST http://127.0.0.1:8080/v1/messages \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer demo-mcp-secret-key" \
  -d '{"jsonrpc":"2.0","id":"walkthrough-summary-3","method":"tools/call","params":{"name":"get_deal_audit_summary","arguments":{}}}'

# 2. MCP resources/read -> dealdesk://audit/ledger
curl -s -X POST http://127.0.0.1:8080/v1/messages \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer demo-mcp-secret-key" \
  -d '{"jsonrpc":"2.0","id":"walkthrough-resource-4","method":"resources/read","params":{"uri":"dealdesk://audit/ledger"}}'

# 3. Verify SQLite WAL ledger & JSONL logs on disk
python3 -c "import sqlite3; c=sqlite3.connect('data/real_ledger.db'); print(c.execute('SELECT deal_id, action_type, risk_score, quarantined FROM audit_events WHERE deal_id = \"deal-rag-2026-001\"').fetchall())"
ls -la audit_logs/
```

**Expected Output Highlights:**
- `get_deal_audit_summary` and `dealdesk://audit/ledger` both return `flagged_count >= 1` and `total_events >= 1` (`{"total_events": 1, "quarantined_count": 0, "approved_count": 0, "rejected_count": 0, "flagged_count": 1, "escalated_count": 0}` on a fresh ledger).
- SQLite `audit_events` contains `[('deal-rag-2026-001', 'FLAG_DISCLOSURE_CONTRADICTION', 4, 0)]`, and `audit_logs/` contains the corresponding rotated `.jsonl` audit log file.

---

## Test 1 — Local CLI Dry-Run & Live Audit (Offline Deterministic Path)

Verifies `real-estate-deal-desk-mcp audit` against the bundled sample packets in [`samples/`](../samples/).

### 1A. Clean Deal Packet (`samples/deal_packet_clean.json`)

- **Cap Rate:** `$35,000 / $500,000 = 7.00%` (`>= 5.5%` pass)
- **Cash-on-Cash:** `$12,000 / $125,000 = 9.60%` (`>= 7.0%` pass)
- **FEMA Flood Zone:** `X` (non-high-risk)
- **Expected Result:** `APPROVE_DEAL_BRIEF`, `risk_score: 1`, `quarantined: false`, `target_stage: "APPROVED_FOR_CLOSING"`, and a 64-char hex HMAC-SHA256 `plan_signature`.

**POSIX (`bash` / `zsh`):**
```bash
# Dry-run (no ledger writes)
real-estate-deal-desk-mcp audit samples/deal_packet_clean.json --dry-run

# Live audit (dry_run: false)
real-estate-deal-desk-mcp audit samples/deal_packet_clean.json
```

**Windows (`PowerShell`):**
```powershell
# Dry-run (no ledger writes)
real-estate-deal-desk-mcp audit samples/deal_packet_clean.json --dry-run

# Live audit (dry_run: false)
real-estate-deal-desk-mcp audit samples/deal_packet_clean.json
```

**Expected Output Highlights:**
```json
{
  "deal_id": "deal-sample-clean-001",
  "engine_tier": "deterministic",
  "actions": [
    {
      "action_type": "APPROVE_DEAL_BRIEF",
      "risk_score": 1,
      "quarantined": false
    }
  ],
  "execution_payload": {
    "crm_sync_payload": {
      "deal_id": "deal-sample-clean-001",
      "target_stage": "APPROVED_FOR_CLOSING",
      "pii_masked": true
    }
  },
  "plan_digest": "<64-char sha256 hex>",
  "plan_signature": "<64-char hmac-sha256 hex>",
  "dry_run": true,
  "used_fallback_thresholds": false
}
```

### 1B. Contradiction + FEMA Flood Zone `AE` + PII Redaction (`samples/deal_packet_contradiction_flood.json`)

[`samples/deal_packet_contradiction_flood.json`](../samples/deal_packet_contradiction_flood.json) contains:
- Seller disclosure claiming `water_intrusion_reported: false` and `roof_age_years: 4.0`, contradicted by Home Inspection (`water_intrusion_found: true`, `estimated_roof_age_years: 12.0`, delta `8 > 3` years).
- `fema_flood_zone: "AE"`.
- Embedded PII in `seller_disclosure.notes`: `seller@example.com`, `123-45-6789`, and `acct 9988776655`.

**POSIX (`bash` / `zsh`) & Windows (`PowerShell`):**
```bash
real-estate-deal-desk-mcp audit samples/deal_packet_contradiction_flood.json --dry-run
```

**Expected Output Highlights:**
- `actions[0].action_type`: `"FLAG_DISCLOSURE_CONTRADICTION"` (`risk_score: 4`)
- `actions[1].action_type`: `"ESCALATE_FLOOD_ZONE_RISK"` (`risk_score: 4`)
- `execution_payload.crm_sync_payload.target_stage`: `"HOLD_DISCLOSURE_AUDIT"`
- `execution_payload.broker_escalation_notice.escalation_required`: `true`
- `execution_payload.broker_escalation_notice.sanitized_summary`: redacts SSN to `***-**-****`, email to `[REDACTED_EMAIL]`, and account to `[REDACTED_ACCOUNT]`.

---

## Test 2 — Manual Underwriting Math Rejection (`Cap Rate < 5.5%` / `Cash-on-Cash < 7.0%`)

Create a test deal packet with an `$800,000` purchase price and low NOI (`$28,000` -> `3.50%` Cap Rate) and low cash flow (`$8,000` on `$200,000` cash invested -> `4.00%` Cash-on-Cash).

### 2A. Create `data/manual_reject_underwriting.json`

**POSIX (`bash` / `zsh`):**
```bash
mkdir -p data
cat <<'EOF' > data/manual_reject_underwriting.json
{
  "deal_id": "deal-manual-reject-003",
  "property_address": "410 Overpriced Blvd, Austin, TX 78701",
  "purchase_price": 800000.0,
  "noi": 28000.0,
  "annual_pre_tax_cash_flow": 8000.0,
  "total_cash_invested": 200000.0,
  "monthly_piti": 4100.0,
  "monthly_hoa": 250.0,
  "fema_flood_zone": "X",
  "deal_type": "investment",
  "seller_id": "seller-uw-501",
  "buyer_id": "buyer-uw-601",
  "seller_disclosure": {
    "water_intrusion_reported": false,
    "foundation_defects_reported": false,
    "roof_age_years": 4.0,
    "unpermitted_work_reported": false,
    "notes": "Clean disclosure; all mechanicals serviced."
  },
  "home_inspection": {
    "water_intrusion_found": false,
    "foundation_defects_found": false,
    "estimated_roof_age_years": 5.0,
    "unpermitted_work_found": false,
    "notes": "No structural or moisture defects found."
  },
  "hoa_bylaws": {
    "rental_ban": false,
    "short_term_rental_ban": false,
    "special_assessment_pending": false,
    "notes": "Long-term leases permitted."
  },
  "rent_roll": {
    "unit_1": 2950.0
  },
  "property_comps": [
    {
      "comp_address": "412 Overpriced Blvd, Austin, TX 78701",
      "sale_price": 760000.0,
      "cap_rate": 0.048,
      "distance_miles": 0.1
    }
  ]
}
EOF
```

**Windows (`PowerShell`):**
```powershell
New-Item -ItemType Directory -Force -Path data | Out-Null
@'
{
  "deal_id": "deal-manual-reject-003",
  "property_address": "410 Overpriced Blvd, Austin, TX 78701",
  "purchase_price": 800000.0,
  "noi": 28000.0,
  "annual_pre_tax_cash_flow": 8000.0,
  "total_cash_invested": 200000.0,
  "monthly_piti": 4100.0,
  "monthly_hoa": 250.0,
  "fema_flood_zone": "X",
  "deal_type": "investment",
  "seller_id": "seller-uw-501",
  "buyer_id": "buyer-uw-601",
  "seller_disclosure": {
    "water_intrusion_reported": false,
    "foundation_defects_reported": false,
    "roof_age_years": 4.0,
    "unpermitted_work_reported": false,
    "notes": "Clean disclosure; all mechanicals serviced."
  },
  "home_inspection": {
    "water_intrusion_found": false,
    "foundation_defects_found": false,
    "estimated_roof_age_years": 5.0,
    "unpermitted_work_found": false,
    "notes": "No structural or moisture defects found."
  },
  "hoa_bylaws": {
    "rental_ban": false,
    "short_term_rental_ban": false,
    "special_assessment_pending": false,
    "notes": "Long-term leases permitted."
  },
  "rent_roll": {
    "unit_1": 2950.0
  },
  "property_comps": [
    {
      "comp_address": "412 Overpriced Blvd, Austin, TX 78701",
      "sale_price": 760000.0,
      "cap_rate": 0.048,
      "distance_miles": 0.1
    }
  ]
}
'@ | Set-Content -Path data/manual_reject_underwriting.json -Encoding utf8
```

### 2B. Run the Underwriting Audit

```bash
real-estate-deal-desk-mcp audit data/manual_reject_underwriting.json --dry-run
```

**Expected Output Highlights:**
- `underwriting_metrics.cap_rate`: `0.035` (`passes_cap_rate: false`)
- `underwriting_metrics.cash_on_cash_return`: `0.04` (`passes_cash_on_cash: false`)
- `actions[0].action_type`: `"REJECT_UNDERWRITING_MATH"` (`risk_score: 3`, `quarantined: false`)
- `execution_payload.crm_sync_payload.target_stage`: `"REJECTED_UNDERWRITING"`

---

## Test 3 — Full Hybrid RAG Pipeline (`PostgreSQL 16 + pgvector`) via Docker Compose

Verifies the containerized stack ([`docker-compose.yml`](../docker-compose.yml)), `pgvector` extension + `deal_document_chunks` schema, multi-document packet ingestion (`ingest_deal_packet`), hybrid semantic + lexical RRF queries, and SQLite WAL + JSONL audit persistence.

### 3A. Start the Docker Compose Stack

```bash
docker compose up -d --build
docker compose ps
```

Confirm both `deal-desk-pgvector` (`healthy`) and `real-estate-deal-desk-mcp` (`healthy`) are running on ports `5432` and `8080`.

### 3B. Initialize `pgvector` Extension & `deal_document_chunks` Table

```bash
docker exec -i deal-desk-pgvector psql -U postgres -d real_estate_deal_desk <<'SQL'
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS deal_document_chunks (
    chunk_id TEXT PRIMARY KEY,
    deal_id TEXT NOT NULL,
    doc_type TEXT NOT NULL,
    content TEXT NOT NULL,
    embedding vector(3) NOT NULL,
    content_tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED
);

CREATE INDEX IF NOT EXISTS idx_deal_chunks_tsv ON deal_document_chunks USING GIN (content_tsv);
SQL
```

### 3C. Ingest a Multi-Document Deal Packet (`ingest_deal_packet`)

Send `samples/deal_packet_contradiction_flood.json` to `/v1/messages` (this chunks the packet into 4 bounded `RAGChunk` documents and records `deal_packets_processed` in the SQLite WAL ledger):

**POSIX (`bash` / `zsh`):**
```bash
python3 - <<'PY'
import json, urllib.request
from pathlib import Path

packet = json.loads(Path("samples/deal_packet_contradiction_flood.json").read_text(encoding="utf-8"))
req_body = json.dumps({
    "jsonrpc": "2.0",
    "id": "ingest-1",
    "method": "tools/call",
    "params": {"name": "ingest_deal_packet", "arguments": {"deal_packet": packet}},
}).encode("utf-8")

req = urllib.request.Request(
    "http://127.0.0.1:8080/v1/messages",
    data=req_body,
    headers={"Content-Type": "application/json"},
)
with urllib.request.urlopen(req, timeout=10) as resp:
    print(resp.read().decode("utf-8"))
PY
```

**Windows (`PowerShell`):**
```powershell
python -c "import json, urllib.request; from pathlib import Path; p=json.loads(Path('samples/deal_packet_contradiction_flood.json').read_text(encoding='utf-8')); body=json.dumps({'jsonrpc':'2.0','id':'ingest-1','method':'tools/call','params':{'name':'ingest_deal_packet','arguments':{'deal_packet':p}}}).encode('utf-8'); req=urllib.request.Request('http://127.0.0.1:8080/v1/messages', data=body, headers={'Content-Type':'application/json'}); print(urllib.request.urlopen(req, timeout=10).read().decode('utf-8'))"
```

Expected response contains `"chunks_ingested": 4`, `"doc_types": ["home_inspection", "hoa_bylaws", "property_comps", "seller_disclosure"]`, `"status": "ingested"`.

### 3D. Seed Chunks & Run Hybrid Semantic + Keyword RRF Query in `pgvector`

Insert the 4 extracted chunks into `deal_document_chunks` and execute the exact Reciprocal Rank Fusion (`HYBRID_RRF_SQL` from [`src/real_estate_deal_desk_mcp/rag/store.py`](../src/real_estate_deal_desk_mcp/rag/store.py)) query:

```bash
docker exec -i deal-desk-pgvector psql -U postgres -d real_estate_deal_desk <<'SQL'
INSERT INTO deal_document_chunks (chunk_id, deal_id, doc_type, content, embedding)
VALUES
  ('deal-sample-risk-002:seller_disclosure:0', 'deal-sample-risk-002', 'seller_disclosure', '{"water_intrusion_reported":false,"roof_age_years":4.0,"notes":"Seller reports no leaks."}', '[0.1,0.2,0.7]'),
  ('deal-sample-risk-002:home_inspection:1', 'deal-sample-risk-002', 'home_inspection', '{"water_intrusion_found":true,"estimated_roof_age_years":12.0,"notes":"Active moisture intrusion in crawlspace; roof shingles ~12 years old."}', '[0.9,0.1,0.1]'),
  ('deal-sample-risk-002:hoa_bylaws:2', 'deal-sample-risk-002', 'hoa_bylaws', '{"rental_ban":false,"notes":"Flood insurance rider required by HOA."}', '[0.2,0.8,0.1]'),
  ('deal-sample-risk-002:property_comps:3', 'deal-sample-risk-002', 'property_comps', '{"comp_address":"1884 Bayou Bend Dr","sale_price":445000.0}', '[0.1,0.1,0.9]')
ON CONFLICT (chunk_id) DO NOTHING;

WITH semantic AS (
    SELECT chunk_id, deal_id, doc_type, content,
           ROW_NUMBER() OVER (ORDER BY embedding <=> '[0.85,0.15,0.10]'::vector) AS rank
    FROM deal_document_chunks
    WHERE deal_id = 'deal-sample-risk-002'
    LIMIT 20
),
lexical AS (
    SELECT chunk_id, deal_id, doc_type, content,
           ROW_NUMBER() OVER (
               ORDER BY ts_rank_cd(content_tsv, plainto_tsquery('english', 'moisture roof')) DESC
           ) AS rank
    FROM deal_document_chunks
    WHERE deal_id = 'deal-sample-risk-002'
      AND content_tsv @@ plainto_tsquery('english', 'moisture roof')
    LIMIT 20
)
SELECT COALESCE(s.chunk_id, l.chunk_id) AS chunk_id,
       COALESCE(s.doc_type, l.doc_type) AS doc_type,
       ROUND((COALESCE(1.0 / (60 + s.rank), 0.0) + COALESCE(1.0 / (60 + l.rank), 0.0))::numeric, 6) AS rrf_score
FROM semantic s
FULL OUTER JOIN lexical l ON s.chunk_id = l.chunk_id
ORDER BY rrf_score DESC
LIMIT 5;
SQL
```

`home_inspection` ranks `#1` with the highest combined `rrf_score` (`~0.032787`).

### 3E. Inspect SQLite WAL Audit Entries & Daily JSONL Logs

```bash
python3 -c "import sqlite3; conn=sqlite3.connect('data/real_ledger.db'); print('WAL mode:', conn.execute('PRAGMA journal_mode;').fetchone()); print('Schema version:', conn.execute('PRAGMA user_version;').fetchone()); print('Events:', conn.execute('SELECT event_id, deal_id, action_type, risk_score, quarantined FROM audit_events ORDER BY timestamp_utc DESC LIMIT 5').fetchall())"
```

And check the rotated JSONL audit files:
```bash
ls -la audit_logs/
```

When finished with Docker Compose:
```bash
docker compose down
```

---

## Test 4 — Authenticated MCP `/v1/sse` HTTP Gateway & Security Guardrail Probes

Start a local authenticated SSE server (`REQUIRE_AUTH=true`, `MCP_API_KEY=demo-mcp-secret-key`):

**POSIX (`bash` / `zsh`):**
```bash
export REQUIRE_AUTH=true
export MCP_API_KEY="demo-mcp-secret-key"
export PLAN_SIGNING_SECRET="local-demo-secret"
real-estate-deal-desk-mcp serve-sse --host 127.0.0.1 --port 8080
```

**Windows (`PowerShell`):**
```powershell
$env:REQUIRE_AUTH = "true"
$env:MCP_API_KEY = "demo-mcp-secret-key"
$env:PLAN_SIGNING_SECRET = "local-demo-secret"
real-estate-deal-desk-mcp serve-sse --host 127.0.0.1 --port 8080
```

Open a **second terminal** to run the probes below.

### 4A. Health & Readiness Probes (`HTTP 200`)

**POSIX (`bash` / `zsh`):**
```bash
curl -i http://127.0.0.1:8080/health
curl -i http://127.0.0.1:8080/ready
```

**Windows (`PowerShell`):**
```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:8080/health"
Invoke-RestMethod -Uri "http://127.0.0.1:8080/ready"
```

### 4B. Unauthorized Request Without `MCP_API_KEY` (`HTTP 401`)

**POSIX (`bash` / `zsh`):**
```bash
curl -i -X POST http://127.0.0.1:8080/v1/messages \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

**Windows (`PowerShell`):**
```powershell
try {
    Invoke-WebRequest -Uri "http://127.0.0.1:8080/v1/messages" -Method Post -ContentType "application/json" -Body '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
} catch {
    Write-Host "HTTP Status:" $_.Exception.Response.StatusCode.value__
}
```
Expected: `HTTP 401 Unauthorized` (`{"detail":"Invalid or missing API key."}`).

### 4C. Authorized JSON-RPC `tools/call` (`ingest_deal_packet`, `audit_property_deal`, `get_deal_audit_summary`)

> **Note:** `audit_property_deal` looks up the ingested packet by `deal_id`, so run `ingest_deal_packet` first in the same server session.

**POSIX (`bash` / `zsh`):**
```bash
# 1. Ingest samples/deal_packet_contradiction_flood.json
python3 - <<'PY'
import json, urllib.request
from pathlib import Path

pkt = json.loads(Path("samples/deal_packet_contradiction_flood.json").read_text(encoding="utf-8"))
body = json.dumps({
    "jsonrpc": "2.0",
    "id": "call-ingest",
    "method": "tools/call",
    "params": {"name": "ingest_deal_packet", "arguments": {"deal_packet": pkt}},
}).encode("utf-8")
req = urllib.request.Request(
    "http://127.0.0.1:8080/v1/messages",
    data=body,
    headers={"Content-Type": "application/json", "Authorization": "Bearer demo-mcp-secret-key"},
)
with urllib.request.urlopen(req, timeout=10) as r:
    print(r.read().decode("utf-8"))
PY

# 2. Call audit_property_deal
curl -s -X POST http://127.0.0.1:8080/v1/messages \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer demo-mcp-secret-key" \
  -d '{"jsonrpc":"2.0","id":"call-audit","method":"tools/call","params":{"name":"audit_property_deal","arguments":{"deal_id":"deal-sample-risk-002","dry_run":false}}}'

# 3. Call get_deal_audit_summary
curl -s -X POST http://127.0.0.1:8080/v1/messages \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer demo-mcp-secret-key" \
  -d '{"jsonrpc":"2.0","id":"call-summary","method":"tools/call","params":{"name":"get_deal_audit_summary","arguments":{}}}'
```

**Windows (`PowerShell`):**
```powershell
$headers = @{ "Authorization" = "Bearer demo-mcp-secret-key"; "Content-Type" = "application/json" }

# 1. Ingest samples/deal_packet_contradiction_flood.json
$pkt = Get-Content -Raw -Encoding utf8 samples/deal_packet_contradiction_flood.json | ConvertFrom-Json
$ingestBody = @{ jsonrpc = "2.0"; id = "call-ingest"; method = "tools/call"; params = @{ name = "ingest_deal_packet"; arguments = @{ deal_packet = $pkt } } } | ConvertTo-Json -Depth 10
Invoke-RestMethod -Uri "http://127.0.0.1:8080/v1/messages" -Method Post -Headers $headers -Body $ingestBody | ConvertTo-Json -Depth 6

# 2. Call audit_property_deal
$auditBody = '{"jsonrpc":"2.0","id":"call-audit","method":"tools/call","params":{"name":"audit_property_deal","arguments":{"deal_id":"deal-sample-risk-002","dry_run":false}}}'
Invoke-RestMethod -Uri "http://127.0.0.1:8080/v1/messages" -Method Post -Headers $headers -Body $auditBody | ConvertTo-Json -Depth 6

# 3. Call get_deal_audit_summary
$summaryBody = '{"jsonrpc":"2.0","id":"call-summary","method":"tools/call","params":{"name":"get_deal_audit_summary","arguments":{}}}'
Invoke-RestMethod -Uri "http://127.0.0.1:8080/v1/messages" -Method Post -Headers $headers -Body $summaryBody | ConvertTo-Json -Depth 6
```

### 4D. Oversized `> 10MB` Payload Rejection (`HTTP 413`)

Tests `MaxBodySizeMiddleware` (`10,485,760` byte limit):

**POSIX (`bash` / `zsh`):**
```bash
python3 - <<'PY'
import urllib.error, urllib.request

oversized = b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"pad":"' + (b"A" * 10_500_000) + b'"}}'
req = urllib.request.Request(
    "http://127.0.0.1:8080/v1/messages",
    data=oversized,
    headers={"Content-Type": "application/json", "Authorization": "Bearer demo-mcp-secret-key"},
)
try:
    urllib.request.urlopen(req, timeout=10)
except urllib.error.HTTPError as exc:
    print("Status:", exc.code, exc.read().decode("utf-8"))
PY
```

**Windows (`PowerShell`):**
```powershell
python -c "import urllib.error, urllib.request; data=b'{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"ping\",\"params\":{\"pad\":\"'+(b'A'*10500000)+b'\"}}'; req=urllib.request.Request('http://127.0.0.1:8080/v1/messages', data=data, headers={'Content-Type':'application/json','Authorization':'Bearer demo-mcp-secret-key'});`ntry:`n urllib.request.urlopen(req, timeout=10)`nexcept urllib.error.HTTPError as e:`n print('Status:', e.code, e.read().decode('utf-8'))"
```
Expected: `Status: 413 {"detail":"Payload exceeds 10MB limit."}`.

---

## Test 5 — Local MCP `stdio` JSON-RPC 2.0 Transport Test

Pipe line-delimited JSON-RPC 2.0 `initialize` and `resources/read` (`dealdesk://policies/risk-matrix`) requests directly to `real-estate-deal-desk-mcp serve-stdio`:

**POSIX (`bash` / `zsh`):**
```bash
printf '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}\n{"jsonrpc":"2.0","id":2,"method":"resources/read","params":{"uri":"dealdesk://policies/risk-matrix"}}\n' | real-estate-deal-desk-mcp serve-stdio
```

**Windows (`PowerShell`):**
```powershell
@'
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}
{"jsonrpc":"2.0","id":2,"method":"resources/read","params":{"uri":"dealdesk://policies/risk-matrix"}}
'@ | real-estate-deal-desk-mcp serve-stdio
```

**Expected Output (2 JSON-RPC 2.0 lines on `stdout`):**
1. `initialize` response with `"protocolVersion": "2024-11-05"` and `"serverInfo": {"name": "real-estate-deal-desk-mcp", ...}`.
2. `resources/read` response for `dealdesk://policies/risk-matrix` returning the 1–5 risk matrix (`APPROVE_DEAL_BRIEF: 1`, `REJECT_UNDERWRITING_MATH: 3`, `FLAG_DISCLOSURE_CONTRADICTION: 4`, `ESCALATE_FLOOD_ZONE_RISK: 4`, `QUARANTINE_FOR_BROKER_REVIEW: 5`).
