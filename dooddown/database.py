"""Thread-safe SQLite persistence layer for DoodDown (jobs, runs, proxies, records, workers, telemetry)."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS crawl_runs (
    run_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    queue_name TEXT NOT NULL DEFAULT 'workshop',
    status TEXT NOT NULL DEFAULT 'queued',
    use_proxy INTEGER NOT NULL DEFAULT 0,
    noise_profile TEXT NOT NULL DEFAULT 'balanced',
    robots_policy TEXT NOT NULL DEFAULT 'enforce',
    total_jobs INTEGER NOT NULL DEFAULT 0,
    succeeded_jobs INTEGER NOT NULL DEFAULT 0,
    failed_jobs INTEGER NOT NULL DEFAULT 0,
    blocked_jobs INTEGER NOT NULL DEFAULT 0,
    rate_limited_hits INTEGER NOT NULL DEFAULT 0,
    records_saved INTEGER NOT NULL DEFAULT 0,
    dedup_skipped INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crawl_jobs (
    job_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    queue_name TEXT NOT NULL DEFAULT 'workshop',
    source_key TEXT NOT NULL,
    url TEXT NOT NULL,
    job_kind TEXT NOT NULL DEFAULT 'fetch',
    status TEXT NOT NULL DEFAULT 'queued',
    idempotency_key TEXT NOT NULL UNIQUE,
    lease_token TEXT,
    lease_owner TEXT,
    lease_expires_at TEXT,
    fence_token INTEGER NOT NULL DEFAULT 1,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    available_at TEXT NOT NULL,
    http_status INTEGER,
    proxy_used TEXT,
    exit_ip TEXT,
    latency_ms REAL,
    error_category TEXT,
    error_message TEXT,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES crawl_runs(run_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_jobs_claim ON crawl_jobs(queue_name, status, available_at);
CREATE INDEX IF NOT EXISTS idx_jobs_run ON crawl_jobs(run_id, status);

CREATE TABLE IF NOT EXISTS extracted_records (
    record_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    source_key TEXT NOT NULL,
    url TEXT NOT NULL,
    record_type TEXT NOT NULL DEFAULT 'article',
    title TEXT,
    author TEXT,
    published_at TEXT,
    summary TEXT,
    full_text TEXT,
    structured_json TEXT NOT NULL DEFAULT '{}',
    links_json TEXT NOT NULL DEFAULT '[]',
    content_sha256 TEXT NOT NULL,
    bytes_size INTEGER NOT NULL DEFAULT 0,
    completeness TEXT NOT NULL DEFAULT 'full',
    warnings_json TEXT NOT NULL DEFAULT '[]',
    extracted_at TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES crawl_runs(run_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_records_sha ON extracted_records(content_sha256);
CREATE INDEX IF NOT EXISTS idx_records_run ON extracted_records(run_id, extracted_at DESC);

CREATE TABLE IF NOT EXISTS proxies (
    proxy_id TEXT PRIMARY KEY,
    url TEXT NOT NULL UNIQUE,
    protocol TEXT NOT NULL,
    host TEXT NOT NULL,
    port INTEGER NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'custom',
    is_trusted INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    latency_ms REAL NOT NULL DEFAULT 9999.0,
    exit_ip TEXT,
    country TEXT,
    success_count INTEGER NOT NULL DEFAULT 0,
    fail_count INTEGER NOT NULL DEFAULT 0,
    cooldown_until TEXT,
    last_checked_at TEXT,
    last_used_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workers (
    worker_id TEXT PRIMARY KEY,
    slot_index INTEGER NOT NULL,
    queue_name TEXT NOT NULL DEFAULT 'all',
    status TEXT NOT NULL DEFAULT 'idle',
    current_job_id TEXT,
    current_url TEXT,
    jobs_completed INTEGER NOT NULL DEFAULT 0,
    jobs_failed INTEGER NOT NULL DEFAULT 0,
    last_heartbeat_at TEXT NOT NULL,
    started_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS telemetry_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    level TEXT NOT NULL DEFAULT 'info',
    category TEXT NOT NULL DEFAULT 'system',
    worker_id TEXT,
    job_id TEXT,
    message TEXT NOT NULL,
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_created ON telemetry_events(event_id DESC);
"""


class Database:
    """Thread-safe SQLite database wrapper with WAL mode and atomic transactions."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_schema(self) -> None:
        with self._write_lock:
            conn = self._connect()
            try:
                conn.executescript(SCHEMA_SQL)
                conn.commit()
            finally:
                conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock:
            conn = self._connect()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    def emit_event(
        self,
        message: str,
        *,
        level: str = "info",
        category: str = "system",
        worker_id: str | None = None,
        job_id: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        meta_str = json.dumps(meta or {}, ensure_ascii=False)
        with self.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO telemetry_events (level, category, worker_id, job_id, message, meta_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (level, category, worker_id, job_id, message, meta_str, now),
            )
            event_id = cur.lastrowid
            # Keep table bounded to last 1000 events
            conn.execute(
                "DELETE FROM telemetry_events WHERE event_id < ?",
                (max(0, (event_id or 0) - 1000),),
            )
        return {
            "event_id": event_id,
            "level": level,
            "category": category,
            "worker_id": worker_id,
            "job_id": job_id,
            "message": message,
            "meta": meta or {},
            "created_at": now,
        }

    def list_events(self, limit: int = 80, after_id: int = 0) -> list[dict[str, Any]]:
        with self.read() as conn:
            if after_id > 0:
                rows = conn.execute(
                    "SELECT * FROM telemetry_events WHERE event_id > ? ORDER BY event_id ASC LIMIT ?",
                    (after_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM telemetry_events ORDER BY event_id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
                rows = list(reversed(rows))
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "event_id": r["event_id"],
                    "level": r["level"],
                    "category": r["category"],
                    "worker_id": r["worker_id"],
                    "job_id": r["job_id"],
                    "message": r["message"],
                    "meta": json.loads(r["meta_json"] or "{}"),
                    "created_at": r["created_at"],
                }
            )
        return out
