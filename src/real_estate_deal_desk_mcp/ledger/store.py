"""SQLite WAL audit ledger with write-only FileLock, MVCC read-bypass, and JSONL logs."""

from __future__ import annotations

import asyncio
import re
import sqlite3
import threading
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from filelock import FileLock

from real_estate_deal_desk_mcp.models.audit import AuditLedgerEntry, AuditSummary
from real_estate_deal_desk_mcp.models.enums import ActionType, EngineTier
from real_estate_deal_desk_mcp.observability import TelemetryManager, get_default_telemetry

SCHEMA_VERSION = 2
DEFAULT_MAX_FILE_BYTES = 50 * 1024 * 1024
DEFAULT_MAX_RETENTION_DAYS = 30
DEFAULT_MAX_TOTAL_BYTES = 500 * 1024 * 1024
DEFAULT_WAL_THRESHOLD_BYTES = 50 * 1024 * 1024
DEFAULT_PASSIVE_CHECKPOINT_INTERVAL = 100

_JSONL_DATE_RE = re.compile(r"^audit-(\d{4}-\d{2}-\d{2})(?:\.\d+)?\.jsonl$")


class AuditLedgerStore:
    """Thread-safe SQLite WAL + daily rotated/pruned JSONL audit ledger."""

    def __init__(
        self,
        db_path: Path,
        audit_log_dir: Path,
        filelock_timeout_sec: float = 10.0,
        *,
        max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
        max_retention_days: int = DEFAULT_MAX_RETENTION_DAYS,
        max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES,
        wal_checkpoint_threshold_bytes: int = DEFAULT_WAL_THRESHOLD_BYTES,
        passive_checkpoint_interval: int = DEFAULT_PASSIVE_CHECKPOINT_INTERVAL,
        telemetry: TelemetryManager | None = None,
    ) -> None:
        self._db_path = db_path
        self._lock_path = Path(f"{db_path}.lock")
        self._audit_log_dir = audit_log_dir
        self._filelock_timeout_sec = filelock_timeout_sec
        self._max_file_bytes = max_file_bytes
        self._max_retention_days = max_retention_days
        self._max_total_bytes = max_total_bytes
        self._wal_checkpoint_threshold_bytes = wal_checkpoint_threshold_bytes
        self._passive_checkpoint_interval = max(1, passive_checkpoint_interval)
        self._telemetry = telemetry

        self._metrics_lock = threading.Lock()
        self._write_count = 0
        self._deal_packets_processed = 0
        self._properties_audited = 0
        self._contradictions_flagged = 0
        self._flood_risks_flagged = 0
        self._underwriting_rejections = 0
        self._quarantined_actions = 0
        self._approved_actions = 0

        self._initialize_schema()

    def _get_telemetry(self) -> TelemetryManager:
        return self._telemetry or get_default_telemetry()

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
                        conn.execute("PRAGMA user_version = 1;")
                if version < 2:
                    with conn:
                        conn.execute(
                            "CREATE INDEX IF NOT EXISTS idx_audit_deal_id ON audit_events(deal_id);"
                        )
                        conn.execute(
                            "CREATE INDEX IF NOT EXISTS idx_audit_timestamp_utc "
                            "ON audit_events(timestamp_utc);"
                        )
                        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION};")
            finally:
                conn.close()

    def get_schema_version(self) -> int:
        """Read current PRAGMA user_version via MVCC read-bypass (no FileLock)."""
        conn = self._connect()
        try:
            return int(conn.execute("PRAGMA user_version;").fetchone()[0])
        finally:
            conn.close()

    def record_packet_processed(self) -> None:
        """Thread-safely increment in-memory count of deal packets processed."""
        with self._metrics_lock:
            self._deal_packets_processed += 1

    def record_property_audited(self) -> None:
        """Thread-safely increment in-memory count of properties audited."""
        with self._metrics_lock:
            self._properties_audited += 1

    def get_in_memory_metrics(self) -> dict[str, int]:
        """Return a thread-safe snapshot of in-memory deal audit counters."""
        with self._metrics_lock:
            return {
                "deal_packets_processed": self._deal_packets_processed,
                "properties_audited": self._properties_audited,
                "contradictions_flagged": self._contradictions_flagged,
                "flood_risks_flagged": self._flood_risks_flagged,
                "underwriting_rejections": self._underwriting_rejections,
                "quarantined_actions": self._quarantined_actions,
                "approved_actions": self._approved_actions,
            }

    def _accumulate_entry_metrics(self, entry: AuditLedgerEntry) -> None:
        with self._metrics_lock:
            self._write_count += 1
            if entry.action_type == "FLAG_DISCLOSURE_CONTRADICTION":
                self._contradictions_flagged += 1
            elif entry.action_type == "ESCALATE_FLOOD_ZONE_RISK":
                self._flood_risks_flagged += 1
            elif entry.action_type == "REJECT_UNDERWRITING_MATH":
                self._underwriting_rejections += 1
            elif entry.action_type == "APPROVE_DEAL_BRIEF":
                self._approved_actions += 1
            if entry.quarantined:
                self._quarantined_actions += 1

    def _write_jsonl_rotated(self, entry: AuditLedgerEntry) -> Path:
        """Write JSONL entry with daily rotation and 50MB per-file ceiling."""
        day_str = entry.timestamp_utc.astimezone(UTC).strftime("%Y-%m-%d")
        active_path = self._audit_log_dir / f"audit-{day_str}.jsonl"
        line = entry.model_dump_json() + "\n"
        line_bytes_len = len(line.encode("utf-8"))

        if active_path.exists() and active_path.stat().st_size + line_bytes_len > (
            self._max_file_bytes
        ):
            seq = 1
            while True:
                rotated_path = self._audit_log_dir / f"audit-{day_str}.{seq}.jsonl"
                if not rotated_path.exists():
                    active_path.rename(rotated_path)
                    break
                seq += 1

        with active_path.open("a", encoding="utf-8") as handle:
            handle.write(line)
        return active_path

    @staticmethod
    def _parse_log_date(path: Path) -> date | None:
        match = _JSONL_DATE_RE.match(path.name)
        if not match:
            return None
        try:
            return date.fromisoformat(match.group(1))
        except ValueError:
            return None

    def _prune_audit_logs_unlocked(
        self,
        now: datetime | None = None,
        protected_path: Path | None = None,
    ) -> int:
        """Prune JSONL logs exceeding retention days or cumulative size cap."""
        if not self._audit_log_dir.exists():
            return 0

        reference_now = (now or datetime.now(UTC)).astimezone(UTC)
        cutoff_date = (reference_now - timedelta(days=self._max_retention_days)).date()
        deleted = 0

        candidates: list[tuple[date, float, Path]] = []
        for path in self._audit_log_dir.glob("audit-*.jsonl"):
            if not path.is_file():
                continue
            parsed_date = self._parse_log_date(path)
            if parsed_date is not None and parsed_date < cutoff_date and path != protected_path:
                path.unlink(missing_ok=True)
                deleted += 1
                continue
            stat = path.stat()
            sort_date = parsed_date or datetime.fromtimestamp(stat.st_mtime, tz=UTC).date()
            candidates.append((sort_date, stat.st_mtime, path))

        candidates.sort(key=lambda item: (item[0], item[1], item[2].name))
        total_bytes = sum(item[2].stat().st_size for item in candidates if item[2].exists())

        for _, _, path in candidates:
            if total_bytes <= self._max_total_bytes:
                break
            if path == protected_path and len(candidates) > 1:
                continue
            if not path.exists():
                continue
            file_size = path.stat().st_size
            path.unlink(missing_ok=True)
            total_bytes -= file_size
            deleted += 1

        return deleted

    def prune_audit_logs(self, now: datetime | None = None) -> int:
        """Prune aged or oversized JSONL audit logs under write lock."""
        with self._acquire_write_lock():
            return self._prune_audit_logs_unlocked(now=now)

    def _maybe_checkpoint_wal_unlocked(self, conn: sqlite3.Connection) -> str | None:
        """Run TRUNCATE if *.db-wal exceeds threshold, else periodic PASSIVE checkpoint."""
        wal_path = Path(f"{self._db_path}-wal")
        if wal_path.exists() and wal_path.stat().st_size >= self._wal_checkpoint_threshold_bytes:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            return "TRUNCATE"
        if self._write_count > 0 and self._write_count % self._passive_checkpoint_interval == 0:
            conn.execute("PRAGMA wal_checkpoint(PASSIVE);")
            return "PASSIVE"
        return None

    def append_event(self, entry: AuditLedgerEntry) -> None:
        """Persist an AuditLedgerEntry to SQLite WAL and daily JSONL using write-only lock."""
        telemetry = self._get_telemetry()
        with telemetry.trace_span(
            "ledger.append_event",
            attributes={"deal_id": entry.deal_id, "action_type": entry.action_type},
        ):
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
                    self._accumulate_entry_metrics(entry)
                    self._maybe_checkpoint_wal_unlocked(conn)
                finally:
                    conn.close()

                written_path = self._write_jsonl_rotated(entry)
                self._prune_audit_logs_unlocked(protected_path=written_path)
            telemetry.ledger_writes_total.add(1, {"action_type": entry.action_type})

    async def append_event_async(self, entry: AuditLedgerEntry) -> None:
        """Offload blocking write mutation to a worker thread via asyncio.to_thread()."""
        await asyncio.to_thread(self.append_event, entry)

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

    async def checkpoint_async(self, mode: str = "PASSIVE") -> None:
        """Offload WAL checkpoint to a worker thread via asyncio.to_thread()."""
        await asyncio.to_thread(self.checkpoint, mode)

    async def prune_audit_logs_async(self, now: datetime | None = None) -> int:
        """Offload JSONL retention pruning to a worker thread via asyncio.to_thread()."""
        return await asyncio.to_thread(self.prune_audit_logs, now)
