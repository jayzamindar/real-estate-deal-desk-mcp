"""SQLite WAL audit ledger with write-only FileLock, MVCC read-bypass, and JSONL logs."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from filelock import FileLock

from real_estate_deal_desk_mcp.models.audit import AuditLedgerEntry, AuditSummary
from real_estate_deal_desk_mcp.models.enums import ActionType, EngineTier

SCHEMA_VERSION = 1


class AuditLedgerStore:
    """Thread-safe SQLite WAL + daily JSONL audit ledger."""

    def __init__(
        self,
        db_path: Path,
        audit_log_dir: Path,
        filelock_timeout_sec: float = 10.0,
    ) -> None:
        self._db_path = db_path
        self._lock_path = Path(f"{db_path}.lock")
        self._audit_log_dir = audit_log_dir
        self._filelock_timeout_sec = filelock_timeout_sec
        self._initialize_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path, timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        return conn

    def _acquire_write_lock(self) -> FileLock:
        """Instantiate a fresh per-operation FileLock (never shared across threads)."""
        return FileLock(str(self._lock_path), timeout=self._filelock_timeout_sec)

    def _initialize_schema(self) -> None:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._audit_log_dir.mkdir(parents=True, exist_ok=True)
        with self._acquire_write_lock():
            conn = self._connect()
            try:
                version = int(conn.execute("PRAGMA user_version;").fetchone()[0])
                if version < 1:
                    with conn:
                        conn.execute(
                            """
                            CREATE TABLE IF NOT EXISTS audit_events (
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
                            "CREATE INDEX IF NOT EXISTS idx_audit_plan_id ON audit_events(plan_id);"
                        )
                        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION};")
            finally:
                conn.close()

    def append_event(self, entry: AuditLedgerEntry) -> None:
        """Persist an AuditLedgerEntry to SQLite WAL and daily JSONL using write-only lock."""
        with self._acquire_write_lock():
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO audit_events (
                            event_id, plan_id, deal_id, event_type,
                            action_type, risk_score, quarantined, engine_tier, timestamp_utc
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            entry.event_id,
                            entry.plan_id,
                            entry.deal_id,
                            entry.event_type,
                            entry.action_type,
                            entry.risk_score,
                            1 if entry.quarantined else 0,
                            entry.engine_tier,
                            entry.timestamp_utc.isoformat(),
                        ),
                    )
            finally:
                conn.close()

            day_str = entry.timestamp_utc.astimezone(UTC).strftime("%Y-%m-%d")
            jsonl_path = self._audit_log_dir / f"audit-{day_str}.jsonl"
            with jsonl_path.open("a", encoding="utf-8") as handle:
                handle.write(entry.model_dump_json() + "\n")

    def get_summary(self) -> AuditSummary:
        """Query cumulative audit metrics via MVCC read-bypass (no FileLock)."""
        conn = self._connect()
        try:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_events,
                    COALESCE(SUM(CASE WHEN quarantined = 1 THEN 1 ELSE 0 END), 0)
                        AS quarantined_count,
                    COALESCE(SUM(CASE WHEN action_type = 'APPROVE_DEAL_BRIEF' THEN 1 ELSE 0 END), 0)
                        AS approved_count,
                    COALESCE(SUM(CASE WHEN action_type = 'REJECT_UNDERWRITING_MATH'
                        THEN 1 ELSE 0 END), 0) AS rejected_count,
                    COALESCE(SUM(CASE WHEN action_type = 'FLAG_DISCLOSURE_CONTRADICTION'
                        THEN 1 ELSE 0 END), 0) AS flagged_count,
                    COALESCE(SUM(CASE WHEN action_type = 'ESCALATE_FLOOD_ZONE_RISK'
                        THEN 1 ELSE 0 END), 0) AS escalated_count
                FROM audit_events;
                """
            ).fetchone()
            return AuditSummary(
                total_events=int(row["total_events"]),
                quarantined_count=int(row["quarantined_count"]),
                approved_count=int(row["approved_count"]),
                rejected_count=int(row["rejected_count"]),
                flagged_count=int(row["flagged_count"]),
                escalated_count=int(row["escalated_count"]),
            )
        finally:
            conn.close()

    def list_events(self, limit: int = 100) -> list[AuditLedgerEntry]:
        """List recent audit events via MVCC read-bypass (no FileLock)."""
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM audit_events ORDER BY timestamp_utc DESC LIMIT ?;",
                (limit,),
            ).fetchall()
            results: list[AuditLedgerEntry] = []
            for row in rows:
                action_val: ActionType = row["action_type"]
                tier_val: EngineTier = row["engine_tier"]
                results.append(
                    AuditLedgerEntry(
                        event_id=str(row["event_id"]),
                        plan_id=str(row["plan_id"]),
                        deal_id=str(row["deal_id"]),
                        event_type=str(row["event_type"]),
                        action_type=action_val,
                        risk_score=int(row["risk_score"]),
                        quarantined=bool(row["quarantined"]),
                        engine_tier=tier_val,
                        timestamp_utc=datetime.fromisoformat(str(row["timestamp_utc"])),
                    )
                )
            return results
        finally:
            conn.close()

    def checkpoint(self, mode: str = "PASSIVE") -> None:
        """Execute a WAL checkpoint under write lock."""
        valid_mode = "TRUNCATE" if mode.upper() == "TRUNCATE" else "PASSIVE"
        with self._acquire_write_lock():
            conn = self._connect()
            try:
                conn.execute(f"PRAGMA wal_checkpoint({valid_mode});")
            finally:
                conn.close()
