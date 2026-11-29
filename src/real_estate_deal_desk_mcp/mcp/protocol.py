"""Shared JSON-RPC 2.0 MCP protocol dispatcher for tools, prompts, and resources."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from real_estate_deal_desk_mcp import __version__
from real_estate_deal_desk_mcp.config import Settings, get_settings
from real_estate_deal_desk_mcp.guardrails import GuardrailEngine
from real_estate_deal_desk_mcp.heuristics import DeterministicHeuristicsEngine
from real_estate_deal_desk_mcp.heuristics.underwriting import load_thresholds_with_fallback
from real_estate_deal_desk_mcp.ledger.store import AuditLedgerStore
from real_estate_deal_desk_mcp.models.audit import AuditLedgerEntry, IngestionResult
from real_estate_deal_desk_mcp.models.deal_packet import DealPacket
from real_estate_deal_desk_mcp.models.enums import normalize_identifier
from real_estate_deal_desk_mcp.models.remediation import DealBriefPlan
from real_estate_deal_desk_mcp.observability import TelemetryManager, get_default_telemetry
from real_estate_deal_desk_mcp.rag.store import HybridRAGStore, build_chunks_from_packet

MCP_PROTOCOL_VERSION = "2024-11-05"

_RISK_MATRIX_POLICY: dict[str, Any] = {
    "scale": {"min": 1, "max": 5},
    "action_risk_scores": {
        "APPROVE_DEAL_BRIEF": 1,
        "REJECT_UNDERWRITING_MATH": 3,
        "FLAG_DISCLOSURE_CONTRADICTION": 4,
        "ESCALATE_FLOOD_ZONE_RISK": 4,
        "QUARANTINE_FOR_BROKER_REVIEW": 5,
    },
    "mandatory_mitigation_threshold": 3,
    "quarantine_rules": [
        "Action outside canonical ActionType allowlist -> INVALID_ACTION_ENUM_TYPE",
        "Risk score >= 3 missing explicit mitigations/rollback -> MISSING_MANDATORY_ROLLBACK",
    ],
}

_DEAL_AUDIT_RUNBOOK_MD = """# Real Estate Deal Desk Audit Runbook

1. **Ingest Deal Packet (`ingest_deal_packet`):**
   - Submit the `DealPacket` (seller disclosure, inspection, HOA bylaws, property comps).
   - Chunks are bounded to <= 1000 tokens and indexed for Hybrid RAG (cosine + `tsvector` RRF).
2. **Audit Property Deal (`audit_property_deal`):**
   - Evaluates Cap Rate (>= 5.5%) and Cash-on-Cash Return (>= 7.0%) for investment deals.
   - Checks cross-document contradictions (water intrusion, foundation, roof delta > 3 yrs,
     unpermitted work, HOA rental bans).
   - Evaluates FEMA Flood Zone compliance (Zones `AE`, `VE` -> Risk 4 escalation).
3. **Generate Signed Deal Brief (`generate_deal_brief`):**
   - Applies `GuardrailEngine` deterministic payload overwrite (`crm_sync_payload`,
     `broker_escalation_notice`, `rollback`).
   - Seals plan with canonical SHA-256 `plan_digest` and HMAC-SHA256 `plan_signature`
     (TTL <= 300s, idempotent by `idempotency_key`).
4. **Verify Ledger (`get_deal_audit_summary`):**
   - Confirm audit events persisted to SQLite WAL (`data/real_ledger.db`) and daily JSONL
     (`audit_logs/`).
"""


def jsonrpc_error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 error response."""
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def _jsonrpc_result(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "result": result,
    }


class MCPProtocolHandler:
    """Stateful MCP protocol handler coordinating RAG, heuristics, guardrails, and ledger."""

    def __init__(
        self,
        settings: Settings | None = None,
        ledger_store: AuditLedgerStore | None = None,
        telemetry: TelemetryManager | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._telemetry = telemetry or get_default_telemetry()
        self._ledger = ledger_store or AuditLedgerStore(
            db_path=self._settings.db_path,
            audit_log_dir=self._settings.audit_log_dir,
            filelock_timeout_sec=self._settings.filelock_timeout_sec,
            max_file_bytes=self._settings.audit_log_max_file_mb * 1024 * 1024,
            max_retention_days=self._settings.audit_log_max_retention_days,
            max_total_bytes=self._settings.audit_log_max_size_mb * 1024 * 1024,
            wal_checkpoint_threshold_bytes=(
                self._settings.wal_checkpoint_threshold_mb * 1024 * 1024
            ),
            telemetry=self._telemetry,
        )
        self._rag_store = HybridRAGStore(self._settings.database_url)
        self._heuristics = DeterministicHeuristicsEngine(
            catalog_path=self._settings.underwriting_thresholds_path
        )
        signing_secret = self._settings.plan_signing_secret or "dev-signing-secret"
        self._guardrails = GuardrailEngine(
            signing_secret=signing_secret,
            environment=self._settings.environment,
        )
        self._packets: dict[str, DealPacket] = {}
        self._persisted_keys: set[str] = set()

    @property
    def telemetry(self) -> TelemetryManager:
        """Return the configured TelemetryManager."""
        return self._telemetry

    @property
    def ledger(self) -> AuditLedgerStore:
        """Return the underlying AuditLedgerStore."""
        return self._ledger

    @property
    def rag_store(self) -> HybridRAGStore:
        """Return the configured HybridRAGStore."""
        return self._rag_store

    def handle_request(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        """Synchronously dispatch a parsed JSON-RPC 2.0 request."""
        request_id = payload.get("id")
        method = payload.get("method")
        params = payload.get("params") or {}

        with self._telemetry.trace_span("mcp.request", {"mcp.method": str(method)}):
            self._telemetry.mcp_requests_total.add(1, {"method": str(method)})

            if method == "notifications/initialized":
                return None

            if method == "initialize":
                return self._handle_initialize(request_id)

            if method == "ping":
                return _jsonrpc_result(request_id, {})

            if method == "tools/list":
                return self._handle_tools_list(request_id)

            if method == "tools/call":
                return self._handle_tools_call(request_id, params)

            if method == "prompts/list":
                return self._handle_prompts_list(request_id)

            if method == "prompts/get":
                return self._handle_prompts_get(request_id, params)

            if method == "resources/list":
                return self._handle_resources_list(request_id)

        if method == "resources/read":
            return self._handle_resources_read(request_id, params)

        return jsonrpc_error(request_id, -32601, f"Method not found: {method}")

    async def handle_request_async(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        """Dispatch a JSON-RPC 2.0 request, offloading blocking FileLock/SQLite writes."""
        method = payload.get("method")
        if method == "tools/call":
            return await asyncio.to_thread(self.handle_request, payload)
        return self.handle_request(payload)

    def _handle_initialize(self, request_id: Any) -> dict[str, Any]:
        return _jsonrpc_result(
            request_id,
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "serverInfo": {
                    "name": "real-estate-deal-desk-mcp",
                    "version": __version__,
                },
                "capabilities": {
                    "tools": {},
                    "prompts": {},
                    "resources": {},
                },
            },
        )

    def _handle_tools_list(self, request_id: Any) -> dict[str, Any]:
        return _jsonrpc_result(
            request_id,
            {
                "tools": [
                    {
                        "name": "ingest_deal_packet",
                        "description": (
                            "Ingests Seller Disclosures, Home Inspections, HOA Bylaws, and "
                            "Property Comps into the Hybrid RAG store."
                        ),
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "deal_packet": {"type": "object"},
                            },
                            "required": ["deal_packet"],
                        },
                    },
                    {
                        "name": "audit_property_deal",
                        "description": (
                            "Runs hybrid RAG + cross-document contradiction + FEMA flood check + "
                            "deterministic underwriting math."
                        ),
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "deal_id": {"type": "string"},
                                "dry_run": {"type": "boolean", "default": False},
                            },
                            "required": ["deal_id"],
                        },
                    },
                    {
                        "name": "generate_deal_brief",
                        "description": (
                            "Produces HMAC-signed deal briefs with deterministic payloads."
                        ),
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "deal_id": {"type": "string"},
                                "idempotency_key": {"type": "string"},
                                "dry_run": {"type": "boolean", "default": False},
                            },
                            "required": ["deal_id", "idempotency_key"],
                        },
                    },
                    {
                        "name": "get_deal_audit_summary",
                        "description": "Returns cumulative audit ledger metrics.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {},
                        },
                    },
                ]
            },
        )

    def _handle_tools_call(self, request_id: Any, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return jsonrpc_error(request_id, -32602, "Tool arguments must be an object.")

        try:
            if name == "ingest_deal_packet":
                raw_packet = arguments.get("deal_packet", arguments)
                result = self.ingest_deal_packet(DealPacket.model_validate(raw_packet))
                return self._tool_success(request_id, result.model_dump(mode="json"))

            if name == "audit_property_deal":
                deal_id = str(arguments.get("deal_id", ""))
                dry_run = bool(arguments.get("dry_run", False))
                plan = self.audit_property_deal(deal_id=deal_id, dry_run=dry_run)
                return self._tool_success(request_id, plan.model_dump(mode="json"))

            if name == "generate_deal_brief":
                deal_id = str(arguments.get("deal_id", ""))
                idempotency_key = str(arguments.get("idempotency_key", ""))
                dry_run = bool(arguments.get("dry_run", False))
                plan = self.generate_deal_brief(
                    deal_id=deal_id,
                    idempotency_key=idempotency_key,
                    dry_run=dry_run,
                )
                return self._tool_success(request_id, plan.model_dump(mode="json"))

            if name == "get_deal_audit_summary":
                summary = self._ledger.get_summary()
                return self._tool_success(request_id, summary.model_dump(mode="json"))
        except (ValidationError, ValueError, KeyError) as exc:
            return _jsonrpc_result(
                request_id,
                {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                },
            )

        return jsonrpc_error(request_id, -32602, f"Unknown tool: {name}")

    @staticmethod
    def _tool_success(request_id: Any, payload: dict[str, Any]) -> dict[str, Any]:
        return _jsonrpc_result(
            request_id,
            {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(payload, ensure_ascii=False),
                    }
                ],
                "isError": False,
            },
        )

    def ingest_deal_packet(self, packet: DealPacket) -> IngestionResult:
        """Index a DealPacket into bounded RAG chunks and register it for audit."""
        with self._telemetry.trace_span("rag.ingest_deal_packet", {"deal_id": packet.deal_id}):
            chunks = build_chunks_from_packet(packet)
            self._packets[packet.deal_id] = packet
            self._ledger.record_packet_processed()
            self._telemetry.rag_searches_total.add(1, {"operation": "ingest"})
            doc_types: list[str] = sorted({str(chunk.doc_type) for chunk in chunks})
            return IngestionResult(
                deal_id=packet.deal_id,
                chunks_ingested=len(chunks),
                doc_types=doc_types,
                status="ingested",
            )

    def audit_property_deal(self, deal_id: str, dry_run: bool = False) -> DealBriefPlan:
        """Evaluate an ingested DealPacket and optionally persist audit ledger events."""
        normalized_id = normalize_identifier(deal_id)
        if normalized_id not in self._packets:
            raise KeyError(f"Deal packet not found for deal_id='{normalized_id}'.")

        packet = self._packets[normalized_id]
        with self._telemetry.trace_span("heuristics.evaluate", {"deal_id": normalized_id}):
            raw_plan = self._heuristics.evaluate(packet)
            self._telemetry.heuristics_evaluations_total.add(1, {"deal_id": normalized_id})

        with self._telemetry.trace_span("guardrails.apply", {"deal_id": normalized_id}):
            signed_plan = self._guardrails.apply(raw_plan, dry_run=dry_run)
            self._telemetry.guardrail_plans_signed_total.add(1)
            quarantined_count = sum(1 for action in signed_plan.actions if action.quarantined)
            if quarantined_count:
                self._telemetry.guardrail_quarantines_total.add(quarantined_count)

        self._ledger.record_property_audited()
        if not dry_run:
            self._record_plan_events(signed_plan, event_type="deal_audited")
        return signed_plan

    def generate_deal_brief(
        self,
        deal_id: str,
        idempotency_key: str,
        dry_run: bool = False,
    ) -> DealBriefPlan:
        """Produce an idempotent HMAC-signed DealBriefPlan and persist audit events."""
        normalized_id = normalize_identifier(deal_id)
        normalized_key = normalize_identifier(idempotency_key)
        if not normalized_key:
            raise ValueError("idempotency_key must not be empty.")
        if normalized_id not in self._packets:
            raise KeyError(f"Deal packet not found for deal_id='{normalized_id}'.")

        packet = self._packets[normalized_id]
        with self._telemetry.trace_span("heuristics.evaluate", {"deal_id": normalized_id}):
            raw_plan = self._heuristics.evaluate(packet, plan_id=normalized_key)
            self._telemetry.heuristics_evaluations_total.add(1, {"deal_id": normalized_id})

        with self._telemetry.trace_span("guardrails.apply", {"deal_id": normalized_id}):
            signed_plan = self._guardrails.apply(
                raw_plan,
                idempotency_key=normalized_key,
                dry_run=dry_run,
            )
            self._telemetry.guardrail_plans_signed_total.add(1)
            quarantined_count = sum(1 for action in signed_plan.actions if action.quarantined)
            if quarantined_count:
                self._telemetry.guardrail_quarantines_total.add(quarantined_count)

        self._ledger.record_property_audited()
        if not dry_run and normalized_key not in self._persisted_keys:
            self._record_plan_events(signed_plan, event_type="deal_brief_generated")
            self._persisted_keys.add(normalized_key)
        return signed_plan

    def _record_plan_events(self, plan: DealBriefPlan, event_type: str) -> None:
        for idx, action in enumerate(plan.actions):
            entry = AuditLedgerEntry(
                event_id=f"{plan.plan_id}:{idx}",
                plan_id=plan.plan_id,
                deal_id=plan.deal_id,
                event_type=event_type,
                action_type=action.action_type,
                risk_score=action.risk_score,
                quarantined=action.quarantined,
                engine_tier=plan.engine_tier,
                timestamp_utc=plan.issued_at,
            )
            self._ledger.append_event(entry)

    def _handle_prompts_list(self, request_id: Any) -> dict[str, Any]:
        return _jsonrpc_result(
            request_id,
            {
                "prompts": [
                    {
                        "name": "deal_audit_runbook",
                        "description": "Step-by-step property deal audit runbook for agents.",
                        "arguments": [
                            {
                                "name": "deal_id",
                                "description": "Target deal identifier",
                                "required": False,
                            }
                        ],
                    },
                    {
                        "name": "broker_escalation_procedure",
                        "description": "High-risk deal quarantine and broker escalation prompt.",
                        "arguments": [
                            {
                                "name": "deal_id",
                                "description": "Target deal identifier",
                                "required": False,
                            },
                            {
                                "name": "quarantine_reason",
                                "description": "Quarantine trigger reason",
                                "required": False,
                            },
                        ],
                    },
                ]
            },
        )

    def _handle_prompts_get(self, request_id: Any, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        args = params.get("arguments") or {}
        deal_id = str(args.get("deal_id", "<deal_id>"))

        if name == "deal_audit_runbook":
            text = (
                f"Execute property deal audit for deal '{deal_id}':\n"
                "1. Call ingest_deal_packet with seller disclosure, home inspection, HOA bylaws, "
                "and property comps.\n"
                "2. Call audit_property_deal to verify Cap Rate >= 5.5%, Cash-on-Cash >= 7.0%, "
                "cross-document contradictions, and FEMA flood zones (AE/VE).\n"
                "3. Call generate_deal_brief with a unique idempotency_key to obtain an "
                "HMAC-SHA256 signed brief.\n"
                "4. Call get_deal_audit_summary to confirm ledger persistence."
            )
            return _jsonrpc_result(
                request_id,
                {
                    "description": "Step-by-step property deal audit runbook for agents.",
                    "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
                },
            )

        if name == "broker_escalation_procedure":
            reason = str(args.get("quarantine_reason", "HIGH_RISK_OR_MISSING_MITIGATION"))
            text = (
                f"Escalate deal '{deal_id}' (reason: {reason}) to Managing Broker:\n"
                "- Do not execute CRM sync directly; verify GuardrailEngine quarantine status.\n"
                "- Confirm all PII (SSN, bank accounts, email, phone) is masked.\n"
                "- Review FEMA Zone AE/VE flood insurance requirements or disclosure "
                "contradictions before releasing quarantine."
            )
            return _jsonrpc_result(
                request_id,
                {
                    "description": "High-risk deal quarantine and broker escalation prompt.",
                    "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
                },
            )

        return jsonrpc_error(request_id, -32602, f"Unknown prompt: {name}")

    def _handle_resources_list(self, request_id: Any) -> dict[str, Any]:
        return _jsonrpc_result(
            request_id,
            {
                "resources": [
                    {
                        "uri": "dealdesk://audit/ledger",
                        "name": "Audit Ledger Summary",
                        "mimeType": "application/json",
                    },
                    {
                        "uri": "dealdesk://policies/risk-matrix",
                        "name": "Safety Risk Matrix",
                        "mimeType": "application/json",
                    },
                    {
                        "uri": "dealdesk://config/underwriting-thresholds",
                        "name": "Underwriting Thresholds Catalog",
                        "mimeType": "application/json",
                    },
                    {
                        "uri": "dealdesk://runbooks/deal-audit",
                        "name": "Deal Audit Operational Runbook",
                        "mimeType": "text/markdown",
                    },
                ]
            },
        )

    def _handle_resources_read(self, request_id: Any, params: dict[str, Any]) -> dict[str, Any]:
        uri = str(params.get("uri", ""))

        if uri == "dealdesk://audit/ledger":
            summary = self._ledger.get_summary().model_dump(mode="json")
            return _jsonrpc_result(
                request_id,
                {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "application/json",
                            "text": json.dumps(summary, ensure_ascii=False),
                        }
                    ]
                },
            )

        if uri == "dealdesk://policies/risk-matrix":
            return _jsonrpc_result(
                request_id,
                {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "application/json",
                            "text": json.dumps(_RISK_MATRIX_POLICY, ensure_ascii=False),
                        }
                    ]
                },
            )

        if uri == "dealdesk://config/underwriting-thresholds":
            thresholds, used_fallback = load_thresholds_with_fallback(
                Path(self._settings.underwriting_thresholds_path)
            )
            payload = {
                **thresholds.model_dump(mode="json"),
                "used_fallback_thresholds": used_fallback,
            }
            return _jsonrpc_result(
                request_id,
                {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "application/json",
                            "text": json.dumps(payload, ensure_ascii=False),
                        }
                    ]
                },
            )

        if uri == "dealdesk://runbooks/deal-audit":
            return _jsonrpc_result(
                request_id,
                {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "text/markdown",
                            "text": _DEAL_AUDIT_RUNBOOK_MD,
                        }
                    ]
                },
            )

        return jsonrpc_error(request_id, -32602, f"Resource not found: {uri}")
