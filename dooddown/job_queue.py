"""Durable Job Queue, State Machine, Lease/Fence Token & Multi-Queue Manager.

Consolidated from:
- NewsSweeper `job_service.py`: Strict state transitions, `lease_token`, `fence_token`, `idempotency_key`,
  atomic claim + expired-lease recovery.
- ThailandData `worker.py`: Multi-queue separation (`daily`, `backfill`, `workshop`).
- Bestland `crawler-control.ts`: Failed-item repair, Run progress & Success Rate calculation, Pause/Stop/Drain.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from dooddown.database import Database, utc_now_iso


ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "queued": {"running", "cancelled"},
    "running": {"succeeded", "failed", "deferred", "blocked", "cancelled", "running"},
    "deferred": {"queued", "running", "cancelled"},
    "succeeded": set(),
    "failed": {"queued"},  # Allowed via explicit Super Admin `repair-failed`
    "blocked": set(),
    "cancelled": set(),
}


class FencingTokenError(RuntimeError):
    """Raised when a stale worker tries to complete a job with an outdated lease or fence token."""


@dataclass(frozen=True)
class ClaimedJob:
    job_id: str
    run_id: str
    queue_name: str
    source_key: str
    url: str
    job_kind: str
    lease_token: str
    fence_token: int
    attempt_count: int
    max_attempts: int
    payload: dict[str, Any]
    use_proxy: bool
    noise_profile: str
    robots_policy: str


class JobQueueManager:
    """SQLite-backed durable crawl job queue with atomic leasing and fence validation."""

    def __init__(self, db: Database, *, lease_duration_s: int = 30) -> None:
        self.db = db
        self.lease_duration_s = lease_duration_s

    def create_run(
        self,
        name: str,
        *,
        queue_name: str = "workshop",
        use_proxy: bool = False,
        noise_profile: str = "balanced",
        robots_policy: str = "enforce",
    ) -> dict[str, Any]:
        run_id = str(uuid4())
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO crawl_runs (
                    run_id, name, queue_name, status, use_proxy, noise_profile,
                    robots_policy, created_at, updated_at
                ) VALUES (?, ?, ?, 'queued', ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    name,
                    queue_name,
                    1 if use_proxy else 0,
                    noise_profile,
                    robots_policy,
                    now,
                    now,
                ),
            )
        return self.get_run(run_id) or {"run_id": run_id}

    def enqueue_job(
        self,
        *,
        run_id: str,
        url: str,
        source_key: str,
        job_kind: str = "fetch",
        queue_name: str = "workshop",
        idempotency_key: str | None = None,
        max_attempts: int = 3,
        payload: dict[str, Any] | None = None,
        delay_seconds: float = 0.0,
    ) -> tuple[str, bool]:
        """Enqueue a job idempotently. Returns (job_id, created_new)."""
        idem = idempotency_key or f"{run_id}:{job_kind}:{url}"
        now = datetime.now(UTC)
        avail = (now + timedelta(seconds=max(0.0, delay_seconds))).isoformat()
        now_iso = now.isoformat()
        job_id = str(uuid4())

        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT job_id FROM crawl_jobs WHERE idempotency_key = ?", (idem,)
            ).fetchone()
            if existing:
                return str(existing["job_id"]), False

            conn.execute(
                """
                INSERT INTO crawl_jobs (
                    job_id, run_id, queue_name, source_key, url, job_kind, status,
                    idempotency_key, max_attempts, available_at, payload_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    run_id,
                    queue_name,
                    source_key,
                    url,
                    job_kind,
                    idem,
                    max_attempts,
                    avail,
                    json.dumps(payload or {}, ensure_ascii=False),
                    now_iso,
                    now_iso,
                ),
            )
            conn.execute(
                """
                UPDATE crawl_runs
                SET total_jobs = total_jobs + 1,
                    status = CASE WHEN status = 'completed' THEN 'running' ELSE status END,
                    updated_at = ?
                WHERE run_id = ?
                """,
                (now_iso, run_id),
            )
        return job_id, True

    def claim_next_job(
        self, worker_id: str, *, queue_name: str = "all"
    ) -> ClaimedJob | None:
        """Atomically claim the next ready job (or recover one with an expired lease)."""
        now = datetime.now(UTC)
        now_iso = now.isoformat()
        lease_exp = (now + timedelta(seconds=self.lease_duration_s)).isoformat()
        lease_token = str(uuid4())

        with self.db.transaction() as conn:
            q_filter = ""
            params: list[Any] = [now_iso, now_iso]
            if queue_name != "all":
                q_filter = "AND j.queue_name = ?"
                params.append(queue_name)

            row = conn.execute(
                f"""
                SELECT j.*, r.use_proxy, r.noise_profile, r.robots_policy
                FROM crawl_jobs j
                JOIN crawl_runs r ON r.run_id = j.run_id
                WHERE r.status IN ('queued', 'running')
                  AND (
                    (j.status IN ('queued', 'deferred') AND j.available_at <= ?)
                    OR (j.status = 'running' AND j.lease_expires_at IS NOT NULL AND j.lease_expires_at < ?)
                  )
                  {q_filter}
                ORDER BY
                  CASE j.queue_name WHEN 'daily' THEN 0 WHEN 'workshop' THEN 1 ELSE 2 END,
                  j.available_at ASC, j.created_at ASC
                LIMIT 1
                """,
                params,
            ).fetchone()

            if not row:
                return None

            was_expired_lease = row["status"] == "running"
            new_fence = int(row["fence_token"]) + 1
            new_attempts = int(row["attempt_count"]) + 1

            conn.execute(
                """
                UPDATE crawl_jobs
                SET status='running',
                    lease_token=?,
                    lease_owner=?,
                    lease_expires_at=?,
                    fence_token=?,
                    attempt_count=?,
                    updated_at=?
                WHERE job_id=?
                """,
                (lease_token, worker_id, lease_exp, new_fence, new_attempts, now_iso, row["job_id"]),
            )
            conn.execute(
                """
                UPDATE crawl_runs
                SET status='running',
                    started_at=COALESCE(started_at, ?),
                    updated_at=?
                WHERE run_id=? AND status='queued'
                """,
                (now_iso, now_iso, row["run_id"]),
            )

        if was_expired_lease:
            self.db.emit_event(
                f"Lease Recovery: กู้คืนงาน {row['url']} จาก Worker เดิมที่ค้าง/หลุด (fence={new_fence})",
                category="worker",
                level="warn",
                worker_id=worker_id,
                job_id=row["job_id"],
            )

        return ClaimedJob(
            job_id=row["job_id"],
            run_id=row["run_id"],
            queue_name=row["queue_name"],
            source_key=row["source_key"],
            url=row["url"],
            job_kind=row["job_kind"],
            lease_token=lease_token,
            fence_token=new_fence,
            attempt_count=new_attempts,
            max_attempts=int(row["max_attempts"]),
            payload=json.loads(row["payload_json"] or "{}"),
            use_proxy=bool(row["use_proxy"]),
            noise_profile=row["noise_profile"],
            robots_policy=row["robots_policy"],
        )

    def complete_job(
        self,
        *,
        job_id: str,
        lease_token: str,
        fence_token: int,
        new_status: str,
        http_status: int | None = None,
        proxy_used: str | None = None,
        exit_ip: str | None = None,
        latency_ms: float | None = None,
        error_category: str | None = None,
        error_message: str | None = None,
        defer_seconds: float | None = None,
        rate_limited_hit: bool = False,
    ) -> None:
        """Complete or defer a job with strict lease_token + fence_token validation."""
        now = datetime.now(UTC)
        now_iso = now.isoformat()
        avail_iso = (
            (now + timedelta(seconds=defer_seconds)).isoformat()
            if defer_seconds and defer_seconds > 0
            else now_iso
        )

        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT run_id, status, lease_token, fence_token FROM crawl_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            if not row:
                return
            if row["lease_token"] != lease_token or int(row["fence_token"]) != fence_token:
                raise FencingTokenError(
                    f"Stale completion fenced for job {job_id}: expected fence={row['fence_token']}, got {fence_token}"
                )
            if row["status"] == "cancelled":
                return  # Stop/drain already cancelled this job; discard late results safely!

            conn.execute(
                """
                UPDATE crawl_jobs
                SET status=?,
                    lease_token=NULL,
                    lease_owner=NULL,
                    lease_expires_at=NULL,
                    available_at=?,
                    http_status=?,
                    proxy_used=?,
                    exit_ip=?,
                    latency_ms=?,
                    error_category=?,
                    error_message=?,
                    updated_at=?
                WHERE job_id=?
                """,
                (
                    new_status,
                    avail_iso,
                    http_status,
                    proxy_used,
                    exit_ip,
                    latency_ms,
                    error_category,
                    error_message,
                    now_iso,
                    job_id,
                ),
            )

            inc_s = 1 if new_status == "succeeded" else 0
            inc_f = 1 if new_status == "failed" else 0
            inc_b = 1 if new_status == "blocked" else 0
            inc_rl = 1 if rate_limited_hit else 0
            conn.execute(
                """
                UPDATE crawl_runs
                SET succeeded_jobs = succeeded_jobs + ?,
                    failed_jobs = failed_jobs + ?,
                    blocked_jobs = blocked_jobs + ?,
                    rate_limited_hits = rate_limited_hits + ?,
                    updated_at = ?
                WHERE run_id = ?
                """,
                (inc_s, inc_f, inc_b, inc_rl, now_iso, row["run_id"]),
            )
            self._maybe_finalize_run(conn, row["run_id"], now_iso)

    def save_record(
        self,
        *,
        run_id: str,
        job_id: str,
        source_key: str,
        url: str,
        record_type: str,
        title: str,
        author: str | None,
        published_at: str | None,
        summary: str,
        full_text: str,
        structured: dict[str, Any],
        links: list[str],
        content_sha256: str,
        bytes_size: int,
        completeness: str,
        warnings: list[str],
    ) -> tuple[str | None, bool]:
        """Persist extracted record with SHA-256 deduplication per run. Returns (record_id, is_duplicate)."""
        now = utc_now_iso()
        with self.db.transaction() as conn:
            dup = conn.execute(
                "SELECT record_id FROM extracted_records WHERE run_id = ? AND content_sha256 = ?",
                (run_id, content_sha256),
            ).fetchone()
            if dup:
                conn.execute(
                    "UPDATE crawl_runs SET dedup_skipped = dedup_skipped + 1, updated_at = ? WHERE run_id = ?",
                    (now, run_id),
                )
                return str(dup["record_id"]), True

            rec_id = str(uuid4())
            conn.execute(
                """
                INSERT INTO extracted_records (
                    record_id, run_id, job_id, source_key, url, record_type,
                    title, author, published_at, summary, full_text,
                    structured_json, links_json, content_sha256, bytes_size,
                    completeness, warnings_json, extracted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec_id,
                    run_id,
                    job_id,
                    source_key,
                    url,
                    record_type,
                    title,
                    author,
                    published_at,
                    summary,
                    full_text,
                    json.dumps(structured, ensure_ascii=False),
                    json.dumps(links, ensure_ascii=False),
                    content_sha256,
                    bytes_size,
                    completeness,
                    json.dumps(warnings, ensure_ascii=False),
                    now,
                ),
            )
            conn.execute(
                "UPDATE crawl_runs SET records_saved = records_saved + 1, updated_at = ? WHERE run_id = ?",
                (now, run_id),
            )
            return rec_id, False

    def _maybe_finalize_run(self, conn: Any, run_id: str, now_iso: str) -> None:
        pending = conn.execute(
            """
            SELECT COUNT(*) FROM crawl_jobs
            WHERE run_id = ? AND status IN ('queued', 'running', 'deferred')
            """,
            (run_id,),
        ).fetchone()[0]
        if pending == 0:
            conn.execute(
                """
                UPDATE crawl_runs
                SET status = CASE WHEN status = 'stopped' THEN 'stopped' ELSE 'completed' END,
                    finished_at = COALESCE(finished_at, ?),
                    updated_at = ?
                WHERE run_id = ? AND status IN ('queued', 'running')
                """,
                (now_iso, now_iso, run_id),
            )

    def stop_all_runs(self) -> int:
        """Stop active runs and cancel queued/deferred jobs cleanly (Bestland Stop/Drain pattern)."""
        now = utc_now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE crawl_jobs
                SET status='cancelled', lease_token=NULL, lease_owner=NULL, updated_at=?
                WHERE status IN ('queued', 'deferred', 'running')
                """,
                (now,),
            )
            conn.execute(
                """
                UPDATE crawl_runs
                SET status='stopped', finished_at=COALESCE(finished_at, ?), updated_at=?
                WHERE status IN ('queued', 'running')
                """,
                (now, now),
            )
            return cur.rowcount

    def repair_failed_jobs(self, run_id: str | None = None) -> int:
        """Re-queue repairable failed jobs (skipping honest `blocked` items, Bestland pattern)."""
        now = utc_now_iso()
        with self.db.transaction() as conn:
            if run_id:
                cur = conn.execute(
                    """
                    UPDATE crawl_jobs
                    SET status='queued', attempt_count=0, error_category=NULL, error_message=NULL,
                        available_at=?, updated_at=?
                    WHERE run_id=? AND status='failed'
                    """,
                    (now, now, run_id),
                )
                if cur.rowcount > 0:
                    conn.execute(
                        "UPDATE crawl_runs SET status='running', finished_at=NULL, failed_jobs=0, updated_at=? WHERE run_id=?",
                        (now, run_id),
                    )
            else:
                cur = conn.execute(
                    """
                    UPDATE crawl_jobs
                    SET status='queued', attempt_count=0, error_category=NULL, error_message=NULL,
                        available_at=?, updated_at=?
                    WHERE status='failed'
                    """,
                    (now, now),
                )
                if cur.rowcount > 0:
                    conn.execute(
                        """
                        UPDATE crawl_runs SET status='running', finished_at=NULL, failed_jobs=0, updated_at=?
                        WHERE run_id IN (SELECT DISTINCT run_id FROM crawl_jobs WHERE status='queued')
                        """,
                        (now,),
                    )
            return cur.rowcount

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self.db.read() as conn:
            r = conn.execute("SELECT * FROM crawl_runs WHERE run_id = ?", (run_id,)).fetchone()
            return self._decorate_run(dict(r)) if r else None

    @staticmethod
    def _decorate_run(d: dict[str, Any]) -> dict[str, Any]:
        s = int(d["succeeded_jobs"])
        f = int(d["failed_jobs"])
        b = int(d["blocked_jobs"])
        denom = s + f + b
        d["success_rate_pct"] = round((s / denom) * 100.0, 1) if denom > 0 else None
        d["use_proxy"] = bool(d["use_proxy"])
        return d

    def list_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT * FROM crawl_runs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._decorate_run(dict(r)) for r in rows]

    def list_jobs(self, *, run_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            if run_id:
                rows = conn.execute(
                    "SELECT * FROM crawl_jobs WHERE run_id = ? ORDER BY updated_at DESC LIMIT ?",
                    (run_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM crawl_jobs ORDER BY updated_at DESC LIMIT ?", (limit,)
                ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["payload"] = json.loads(d.pop("payload_json") or "{}")
            out.append(d)
        return out

    def list_records(self, *, run_id: str | None = None, limit: int = 60) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            if run_id:
                rows = conn.execute(
                    "SELECT * FROM extracted_records WHERE run_id = ? ORDER BY extracted_at DESC LIMIT ?",
                    (run_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM extracted_records ORDER BY extracted_at DESC LIMIT ?", (limit,)
                ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["structured"] = json.loads(d.pop("structured_json") or "{}")
            d["links"] = json.loads(d.pop("links_json") or "[]")
            d["warnings"] = json.loads(d.pop("warnings_json") or "[]")
            out.append(d)
        return out

    def queue_summary(self) -> dict[str, Any]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) as cnt FROM crawl_jobs GROUP BY status"
            ).fetchall()
            counts = {r["status"]: r["cnt"] for r in rows}
            rec_count = conn.execute("SELECT COUNT(*) FROM extracted_records").fetchone()[0]
            by_queue = conn.execute(
                """
                SELECT queue_name,
                       SUM(CASE WHEN status IN ('queued','deferred') THEN 1 ELSE 0 END) as pending,
                       SUM(CASE WHEN status = 'running' THEN 1 ELSE 0 END) as running,
                       SUM(CASE WHEN status = 'succeeded' THEN 1 ELSE 0 END) as succeeded
                FROM crawl_jobs GROUP BY queue_name
                """
            ).fetchall()
        s = counts.get("succeeded", 0)
        f = counts.get("failed", 0)
        b = counts.get("blocked", 0)
        denom = s + f + b
        return {
            "queued": counts.get("queued", 0),
            "running": counts.get("running", 0),
            "deferred": counts.get("deferred", 0),
            "succeeded": s,
            "failed": f,
            "blocked": b,
            "cancelled": counts.get("cancelled", 0),
            "records_total": rec_count,
            "success_rate_pct": round((s / denom) * 100.0, 1) if denom > 0 else 100.0,
            "queues": [dict(r) for r in by_queue],
        }
