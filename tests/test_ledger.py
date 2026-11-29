"""Unit tests for Phase 6 SQLite WAL ledger, JSONL rotation/pruning, and OpenTelemetry."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest
from filelock import FileLock

from real_estate_deal_desk_mcp.ledger import SCHEMA_VERSION, AuditLedgerStore
from real_estate_deal_desk_mcp.models.audit import AuditLedgerEntry
from real_estate_deal_desk_mcp.models.enums import ActionType
from real_estate_deal_desk_mcp.observability import (
    TelemetryManager,
    get_default_telemetry,
    shutdown_default_telemetry,
    trace_span,
)


def _make_entry(
    event_id: str,
    *,
    deal_id: str = "deal-001",
    action_type: ActionType = "APPROVE_DEAL_BRIEF",
    risk_score: int = 1,
    quarantined: bool = False,
    timestamp_utc: datetime | None = None,
) -> AuditLedgerEntry:
    return AuditLedgerEntry(
        event_id=event_id,
        plan_id=f"plan-{event_id}",
        deal_id=deal_id,
        event_type="deal_audited",
        action_type=action_type,
        risk_score=risk_score,
        quarantined=quarantined,
        engine_tier="deterministic",
        timestamp_utc=timestamp_utc or datetime(2026, 11, 29, 12, 0, tzinfo=UTC),
    )


def test_sqlite_wal_pragmas_and_idempotent_v1_to_v2_migration(tmp_path: Path) -> None:
    db_path = tmp_path / "ledger.db"
    log_dir = tmp_path / "audit_logs"

    # Seed a legacy v1 database with one existing event
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute(
            """
            CREATE TABLE audit_events (
                event_id TEXT PRIMARY KEY,
                plan_id TEXT NOT NULL,
                deal_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                action_type TEXT NOT NULL,
                risk_score INTEGER NOT NULL,
                quarantined INTEGER NOT NULL,
                engine_tier TEXT NOT NULL,
                timestamp_utc TEXT NOT NULL
            );
            """
        )
        conn.execute(
            """
            INSERT INTO audit_events VALUES (
                'ev-legacy', 'plan-legacy', 'deal-legacy', 'deal_audited',
                'APPROVE_DEAL_BRIEF', 1, 0, 'deterministic', '2026-11-28T00:00:00+00:00'
            );
            """
        )
        conn.execute("PRAGMA user_version = 1;")
        conn.commit()
    finally:
        conn.close()

    store = AuditLedgerStore(db_path=db_path, audit_log_dir=log_dir)
    assert store.get_schema_version() == SCHEMA_VERSION == 2

    # Re-initializing on an already-migrated DB must be idempotent and preserve rows
    store_again = AuditLedgerStore(db_path=db_path, audit_log_dir=log_dir)
    assert store_again.get_schema_version() == 2
    assert store_again.get_summary().total_events == 1

    # Verify WAL mode and busy_timeout
    check_conn = store._connect()
    try:
        journal_mode = check_conn.execute("PRAGMA journal_mode;").fetchone()[0]
        busy_timeout = check_conn.execute("PRAGMA busy_timeout;").fetchone()[0]
        assert str(journal_mode).lower() == "wal"
        assert int(busy_timeout) == 5000
    finally:
        check_conn.close()


def test_mvcc_read_bypass_succeeds_while_write_lock_held(tmp_path: Path) -> None:
    db_path = tmp_path / "mvcc.db"
    log_dir = tmp_path / "audit_logs"
    store = AuditLedgerStore(db_path=db_path, audit_log_dir=log_dir, filelock_timeout_sec=0.5)
    store.append_event(_make_entry("ev-1"))

    # Hold the write lock externally; MVCC reads must NOT block or touch FileLock
    external_lock = FileLock(f"{db_path}.lock", timeout=1.0)
    with external_lock:
        summary = store.get_summary()
        events = store.list_events(limit=10)
        version = store.get_schema_version()

    assert summary.total_events == 1
    assert len(events) == 1
    assert events[0].event_id == "ev-1"
    assert version == SCHEMA_VERSION


def test_thread_safe_in_memory_accumulation(tmp_path: Path) -> None:
    store = AuditLedgerStore(db_path=tmp_path / "threads.db", audit_log_dir=tmp_path / "logs")

    def worker(idx: int) -> None:
        store.record_packet_processed()
        store.record_property_audited()
        actions: list[tuple[ActionType, int, bool]] = [
            ("APPROVE_DEAL_BRIEF", 1, False),
            ("FLAG_DISCLOSURE_CONTRADICTION", 4, False),
            ("ESCALATE_FLOOD_ZONE_RISK", 4, False),
            ("REJECT_UNDERWRITING_MATH", 3, False),
            ("QUARANTINE_FOR_BROKER_REVIEW", 5, True),
        ]
        action_type, risk_score, quarantined = actions[idx % len(actions)]
        store.append_event(
            _make_entry(
                f"ev-thread-{idx}",
                action_type=action_type,
                risk_score=risk_score,
                quarantined=quarantined,
            )
        )

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(25)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    metrics = store.get_in_memory_metrics()
    assert metrics["deal_packets_processed"] == 25
    assert metrics["properties_audited"] == 25
    assert metrics["approved_actions"] == 5
    assert metrics["contradictions_flagged"] == 5
    assert metrics["flood_risks_flagged"] == 5
    assert metrics["underwriting_rejections"] == 5
    assert metrics["quarantined_actions"] == 5
    assert store.get_summary().total_events == 25


def test_jsonl_daily_rotation_utf8_and_50mb_file_ceiling(tmp_path: Path) -> None:
    log_dir = tmp_path / "audit_logs"
    # Use a small per-file ceiling (350 bytes) to deterministically trigger rotation
    store = AuditLedgerStore(
        db_path=tmp_path / "rot.db",
        audit_log_dir=log_dir,
        max_file_bytes=350,
    )

    for idx in range(4):
        store.append_event(
            _make_entry(
                f"ev-rot-{idx}",
                deal_id=f"deal-café-{idx}",
                timestamp_utc=datetime(2026, 11, 29, 10, idx, tzinfo=UTC),
            )
        )

    files = sorted(p.name for p in log_dir.glob("audit-2026-11-29*.jsonl"))
    assert "audit-2026-11-29.jsonl" in files
    assert len(files) >= 2

    # Verify UTF-8 decoding and valid JSON lines across all rotated files
    parsed_ids: set[str] = set()
    for fname in files:
        content = (log_dir / fname).read_text(encoding="utf-8")
        for line in content.splitlines():
            obj = json.loads(line)
            parsed_ids.add(obj["event_id"])
    assert parsed_ids == {"ev-rot-0", "ev-rot-1", "ev-rot-2", "ev-rot-3"}


def test_jsonl_retention_pruning_30_days_and_cumulative_size_cap(tmp_path: Path) -> None:
    log_dir = tmp_path / "audit_logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    # Seed aged files (> 30 days) and recent files exceeding cumulative cap
    old_file = log_dir / "audit-2026-09-01.jsonl"
    old_file.write_text('{"event_id":"old"}\n', encoding="utf-8")

    recent_1 = log_dir / "audit-2026-11-20.jsonl"
    recent_1.write_text("x" * 300 + "\n", encoding="utf-8")

    recent_2 = log_dir / "audit-2026-11-25.jsonl"
    recent_2.write_text("y" * 300 + "\n", encoding="utf-8")

    store = AuditLedgerStore(
        db_path=tmp_path / "prune.db",
        audit_log_dir=log_dir,
        max_retention_days=30,
        max_total_bytes=400,
    )

    deleted = store.prune_audit_logs(now=datetime(2026, 11, 29, 12, 0, tzinfo=UTC))
    assert deleted >= 2
    assert not old_file.exists()
    assert not recent_1.exists()
    assert recent_2.exists()


def test_wal_passive_and_50mb_truncate_checkpointing(tmp_path: Path) -> None:
    db_path = tmp_path / "wal_ckpt.db"
    store = AuditLedgerStore(
        db_path=db_path,
        audit_log_dir=tmp_path / "logs",
        wal_checkpoint_threshold_bytes=128,
        passive_checkpoint_interval=2,
    )

    executed_pragmas: list[str] = []
    real_connect = store._connect

    class _ConnProxy:
        def __init__(self, inner: sqlite3.Connection) -> None:
            self._inner = inner

        def execute(self, sql: str, *args: object) -> sqlite3.Cursor:
            if "wal_checkpoint" in sql:
                executed_pragmas.append(sql)
            return self._inner.execute(sql, *args)  # type: ignore[arg-type]

        def __enter__(self) -> sqlite3.Connection:
            return self._inner.__enter__()

        def __exit__(self, *args: object) -> None:
            self._inner.__exit__(*args)

        def close(self) -> None:
            self._inner.close()

    with patch.object(store, "_connect", side_effect=lambda: _ConnProxy(real_connect())):
        # Write 1 -> WAL grows beyond 128 bytes -> triggers TRUNCATE
        store.append_event(_make_entry("ev-wal-1"))
        # Explicit passive and truncate checkpoints
        store.checkpoint("PASSIVE")
        store.checkpoint("TRUNCATE")

    assert any("PRAGMA wal_checkpoint(TRUNCATE);" in p for p in executed_pragmas)
    assert any("PRAGMA wal_checkpoint(PASSIVE);" in p for p in executed_pragmas)


@pytest.mark.asyncio
async def test_async_offloading_methods(tmp_path: Path) -> None:
    store = AuditLedgerStore(db_path=tmp_path / "async.db", audit_log_dir=tmp_path / "logs")
    await store.append_event_async(_make_entry("ev-async-1"))
    await store.checkpoint_async("PASSIVE")
    pruned = await store.prune_audit_logs_async()
    assert pruned == 0
    assert store.get_summary().total_events == 1


def test_opentelemetry_trace_span_counters_and_deterministic_shutdown() -> None:
    telemetry = TelemetryManager()
    try:
        with trace_span("test.operation", {"deal_id": "deal-otel-1"}, telemetry=telemetry) as span:
            assert span is not None
            telemetry.ledger_writes_total.add(1)
            telemetry.rag_searches_total.add(1)
            telemetry.heuristics_evaluations_total.add(1)
            telemetry.guardrail_plans_signed_total.add(1)
            telemetry.guardrail_quarantines_total.add(1)
            telemetry.mcp_requests_total.add(1)

        with (
            pytest.raises(RuntimeError, match="boom"),
            trace_span("test.error_op", telemetry=telemetry),
        ):
            raise RuntimeError("boom")
    finally:
        telemetry.shutdown()
        # Idempotent second shutdown must not raise
        telemetry.shutdown()

    assert telemetry.is_shutdown is True

    default_mgr = get_default_telemetry()
    assert default_mgr.is_shutdown is False
    shutdown_default_telemetry()
    assert default_mgr.is_shutdown is True
    # Recreates cleanly after shutdown
    recreated = get_default_telemetry()
    assert recreated.is_shutdown is False
    shutdown_default_telemetry()
