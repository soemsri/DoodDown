"""Autonomous Multi-Slot Crawler Worker Pool.

Consolidated from:
- Bestland `run-crawler-worker.mjs`: Outbound worker loop, Play/Pause/Stop/Drain, live worker scaling (1..8),
  per-operator pacing + jitter, honest anti-bot `blocked` reporting, pagination discovery fan-out.
- NewsSweeper `http_worker.py`: Job claiming with lease/fence tokens, error taxonomy, retry/deferral,
  multi-layer extraction (RSS/Atom/Sitemap/JSON-LD/DOM).
- Billionaire `http_client.py`: Automatic proxy rotation on 429/timeout/bad-payload with quarantine & fallback.
- ThailandData `worker.py`: Multi-queue worker isolation (`daily`, `backfill`, `workshop`).
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from dooddown.config import AppSettings
from dooddown.database import Database, utc_now_iso
from dooddown.extractors import (
    detect_anti_bot_signals,
    extract_html_document,
    parse_rss_or_atom,
    parse_sitemap_xml,
)
from dooddown.job_queue import ClaimedJob, FencingTokenError, JobQueueManager
from dooddown.proxy_pool import ProxyPoolManager, is_bad_proxy_payload, mask_proxy_url
from dooddown.rate_limiter import RateLimiter, extract_domain
from dooddown.retry_policy import (
    ErrorCategory,
    calculate_retry_delay,
    classify_exception,
    classify_http_status,
)
from dooddown.robots_gate import RobotsGate
from dooddown.security import SafeHttpClient, is_allowed_sandbox_url


@dataclass
class _WorkerSlot:
    worker_id: str
    slot_index: int
    queue_name: str
    stop_event: threading.Event
    thread: threading.Thread | None = None


class CrawlerWorkerPool:
    """Manages 1..N live crawler worker threads with Pause/Resume/Stop/Scale controls."""

    def __init__(
        self,
        settings: AppSettings,
        db: Database,
        queue_mgr: JobQueueManager,
        proxy_mgr: ProxyPoolManager,
        rate_limiter: RateLimiter,
        robots_gate: RobotsGate,
    ) -> None:
        self.settings = settings
        self.db = db
        self.queue_mgr = queue_mgr
        self.proxy_mgr = proxy_mgr
        self.rate_limiter = rate_limiter
        self.robots_gate = robots_gate

        self._lock = threading.RLock()
        self._paused = False
        self._slots: dict[str, _WorkerSlot] = {}
        self._target_count = settings.default_workers
        self._http_client = SafeHttpClient(
            user_agent=settings.browser_user_agent,
            sandbox_origin=settings.sandbox_origin,
        )

    @property
    def is_paused(self) -> bool:
        with self._lock:
            return self._paused

    def start(self, count: int | None = None) -> None:
        with self._lock:
            target = max(1, min(self.settings.max_workers, count or self._target_count))
            self._target_count = target
            self._paused = False
            # Clear stale worker rows from previous server restarts
            with self.db.transaction() as conn:
                conn.execute("DELETE FROM workers")
            for idx in range(1, target + 1):
                self._spawn_slot(idx)
        self.db.emit_event(
            f"เริ่มต้น Crawler Worker Pool จำนวน {target} ตัว (พร้อมดึงงานจากคิว)",
            category="worker",
            level="success",
        )

    def _spawn_slot(self, slot_index: int) -> None:
        worker_id = f"worker-{slot_index:02d}"
        if worker_id in self._slots:
            return
        # Assign slot 1 to prioritize daily+all, others serve all queues
        q_name = "all"
        stop_ev = threading.Event()
        slot = _WorkerSlot(
            worker_id=worker_id,
            slot_index=slot_index,
            queue_name=q_name,
            stop_event=stop_ev,
        )
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO workers (worker_id, slot_index, queue_name, status, last_heartbeat_at, started_at)
                VALUES (?, ?, ?, 'idle', ?, ?)
                ON CONFLICT(worker_id) DO UPDATE SET
                    status='idle', current_job_id=NULL, current_url=NULL,
                    last_heartbeat_at=excluded.last_heartbeat_at, started_at=excluded.started_at
                """,
                (worker_id, slot_index, q_name, now, now),
            )
        t = threading.Thread(
            target=self._worker_loop,
            args=(slot,),
            name=f"dooddown-{worker_id}",
            daemon=True,
        )
        slot.thread = t
        self._slots[worker_id] = slot
        t.start()

    def scale(self, new_count: int) -> int:
        """Dynamically scale crawler worker slots (1..8) without dropping queued jobs."""
        clamped = max(1, min(self.settings.max_workers, new_count))
        with self._lock:
            current_indices = sorted(s.slot_index for s in self._slots.values())
            current_n = len(current_indices)
            if clamped > current_n:
                for idx in range(1, clamped + 1):
                    if f"worker-{idx:02d}" not in self._slots:
                        self._spawn_slot(idx)
            elif clamped < current_n:
                to_remove = [
                    s for s in sorted(self._slots.values(), key=lambda x: x.slot_index, reverse=True)
                ][: current_n - clamped]
                for slot in to_remove:
                    slot.stop_event.set()
                    self._slots.pop(slot.worker_id, None)
                    with self.db.transaction() as conn:
                        conn.execute("DELETE FROM workers WHERE worker_id = ?", (slot.worker_id,))
            self._target_count = clamped
        self.db.emit_event(
            f"ปรับขนาด Crawler Worker Pool เป็น {clamped} ตัว (ไม่เสียงานในคิว)",
            category="worker",
            level="info",
        )
        return clamped

    def pause(self) -> None:
        with self._lock:
            self._paused = True
        with self.db.transaction() as conn:
            conn.execute("UPDATE workers SET status='paused' WHERE status='idle'")
        self.db.emit_event("หยุดพัก Crawler Workers ชั่วคราว (งานที่กำลังทำจะจบอย่างปลอดภัย)", category="worker", level="warn")

    def resume(self) -> None:
        with self._lock:
            self._paused = False
        with self.db.transaction() as conn:
            conn.execute("UPDATE workers SET status='idle' WHERE status='paused'")
        self.db.emit_event("เริ่มเดินเครื่อง Crawler Workers ต่อแล้ว", category="worker", level="success")

    def stop_and_drain(self) -> int:
        cancelled = self.queue_mgr.stop_all_runs()
        self.db.emit_event(
            f"สั่ง Stop & Drain — ยกเลิกงานค้างคิว {cancelled} รายการ (ข้อมูลที่เก็บแล้วปลอดภัย)",
            category="worker",
            level="warn",
        )
        return cancelled

    def shutdown(self) -> None:
        with self._lock:
            slots = list(self._slots.values())
            self._slots.clear()
        for slot in slots:
            slot.stop_event.set()
        for slot in slots:
            if slot.thread and slot.thread.is_alive():
                slot.thread.join(timeout=3.0)

    def _heartbeat(
        self,
        worker_id: str,
        *,
        status: str,
        job_id: str | None = None,
        url: str | None = None,
        inc_completed: int = 0,
        inc_failed: int = 0,
    ) -> None:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE workers
                SET status=?,
                    current_job_id=?,
                    current_url=?,
                    jobs_completed=jobs_completed+?,
                    jobs_failed=jobs_failed+?,
                    last_heartbeat_at=?
                WHERE worker_id=?
                """,
                (status, job_id, url, inc_completed, inc_failed, now, worker_id),
            )

    def _worker_loop(self, slot: _WorkerSlot) -> None:
        last_hb = 0.0
        while not slot.stop_event.is_set():
            now_mono = time.monotonic()
            if self.is_paused:
                if now_mono - last_hb >= 2.0:
                    self._heartbeat(slot.worker_id, status="paused")
                    last_hb = now_mono
                slot.stop_event.wait(0.3)
                continue

            job = self.queue_mgr.claim_next_job(slot.worker_id, queue_name=slot.queue_name)
            if job is None:
                if now_mono - last_hb >= 2.0:
                    self._heartbeat(slot.worker_id, status="idle")
                    last_hb = now_mono
                slot.stop_event.wait(0.35)
                continue

            self._heartbeat(slot.worker_id, status="busy", job_id=job.job_id, url=job.url)
            ok = False
            try:
                ok = self._execute_job(slot, job)
            except FencingTokenError as exc:
                self.db.emit_event(
                    f"Fencing Guard: ทิ้งผลลัพธ์ที่มาช้าของงาน {job.url} ({exc})",
                    category="worker",
                    level="warn",
                    worker_id=slot.worker_id,
                    job_id=job.job_id,
                )
            except Exception as exc:
                self.db.emit_event(
                    f"Worker exception on {job.url}: {exc}",
                    category="worker",
                    level="error",
                    worker_id=slot.worker_id,
                    job_id=job.job_id,
                )
            finally:
                self._heartbeat(
                    slot.worker_id,
                    status="paused" if self.is_paused else "idle",
                    inc_completed=1 if ok else 0,
                    inc_failed=0 if ok else 1,
                )
                last_hb = time.monotonic()

    def _execute_job(self, slot: _WorkerSlot, job: ClaimedJob) -> bool:
        domain = extract_domain(job.url)
        is_sandbox = is_allowed_sandbox_url(job.url, self.settings.sandbox_origin)

        # Gate 1: RFC 9309 robots.txt check
        allowed, robots_reason, crawl_delay = self.robots_gate.check(job.url, policy=job.robots_policy)
        if not allowed:
            self.queue_mgr.complete_job(
                job_id=job.job_id,
                lease_token=job.lease_token,
                fence_token=job.fence_token,
                new_status="blocked",
                error_category="blocked",
                error_message=f"robots.txt disallowed ({robots_reason})",
            )
            self.db.emit_event(
                f"[{slot.worker_id}] เคารพ robots.txt — ข้าม {job.url} ({robots_reason})",
                category="robots",
                level="warn",
                worker_id=slot.worker_id,
                job_id=job.job_id,
            )
            return False

        # Gate 2: Per-Domain Rate Limiter & Operator-Group Pacing
        # When proxy pool is enabled for the rate-limited sandbox lab, allow higher parallelism across exit IPs
        limiter_key = f"{domain}:{job.source_key}"
        acquired = False
        for _ in range(15):
            if slot.stop_event.is_set():
                return False
            granted, wait_s, reason = self.rate_limiter.try_acquire(
                limiter_key, profile_override=job.noise_profile
            )
            if granted:
                acquired = True
                break
            if wait_s > 2.5:
                # Defer cleanly back to queue instead of holding worker thread hostage!
                self.queue_mgr.complete_job(
                    job_id=job.job_id,
                    lease_token=job.lease_token,
                    fence_token=job.fence_token,
                    new_status="deferred",
                    error_category="rate_limit",
                    error_message=f"Deferred by {reason} ({wait_s}s)",
                    defer_seconds=wait_s,
                )
                return False
            slot.stop_event.wait(min(wait_s, 0.5))

        if not acquired:
            self.queue_mgr.complete_job(
                job_id=job.job_id,
                lease_token=job.lease_token,
                fence_token=job.fence_token,
                new_status="deferred",
                error_category="rate_limit",
                error_message="Deferred: domain pacing busy",
                defer_seconds=1.5,
            )
            return False

        extra_cooldown = crawl_delay or 0.0
        selected_proxy: dict[str, Any] | None = None
        proxy_display: str | None = None
        exit_ip: str | None = None
        req_headers: dict[str, str] = {}

        try:
            # Gate 3: Proxy / TOR Onion Circuit Selection (if enabled)
            is_tor_sandbox = is_sandbox and job.use_proxy and job.source_key.startswith("sandbox-tor")
            if is_tor_sandbox:
                tor_circuits = [
                    ("Guard(DE)->Middle(NL)->Exit(SE)", "185.220.101.42", False, 340),
                    ("Guard(CH)->Middle(FR)->Exit(DE)", "185.220.102.244", False, 420),
                    ("Guard(NL)->Middle(FI)->Exit(US-Flagged)", "185.220.101.99", True, 390),
                    ("Guard(AT)->Middle(SE)->Exit(CH)", "192.42.116.198", False, 460),
                ]
                if "tor-onion-intel" in job.url:
                    idx_seed = 3  # Clean .onion hidden service circuit
                elif "item=3" in job.url:
                    idx_seed = 2  # Deterministically demonstrate Public TOR Exit Node Block on item=3
                elif "item=2" in job.url:
                    idx_seed = 1
                elif "item=1" in job.url:
                    idx_seed = 0
                else:
                    clean_indices = [0, 1, 3]
                    idx_seed = clean_indices[sum(ord(ch) for ch in job.url) % len(clean_indices)]
                circuit_label, tor_exit_ip, is_flagged, delay_ms = tor_circuits[idx_seed]
                proxy_display = "socks5h://127.0.0.1:9050 (TOR)"
                exit_ip = f"TOR:{circuit_label} ({tor_exit_ip})"
                req_headers["X-DoodDown-Tor-Circuit"] = circuit_label
                req_headers["X-DoodDown-Tor-Exit-IP"] = tor_exit_ip
                req_headers["X-DoodDown-Tor-Flagged"] = "true" if is_flagged else "false"
                req_headers["X-DoodDown-Tor-Delay-Ms"] = str(delay_ms)
                self.db.emit_event(
                    f"[{slot.worker_id}] 🧅 TOR Circuit (socks5h://9050): {circuit_label} → Exit {tor_exit_ip}",
                    category="proxy",
                    level="info",
                    worker_id=slot.worker_id,
                    job_id=job.job_id,
                )
            elif job.use_proxy:
                selected_proxy = self.proxy_mgr.get_next_proxy(for_sandbox=is_sandbox)
                if selected_proxy:
                    proxy_display = mask_proxy_url(selected_proxy["url"])
                    exit_ip = selected_proxy.get("exit_ip") or selected_proxy["host"]
                    if is_sandbox:
                        # Pass virtual exit IP header to Classroom Sandbox so trainees see real per-IP rate limiting!
                        req_headers["X-DoodDown-Exit-Node"] = f"{exit_ip} ({selected_proxy.get('country') or 'TH'})"
                        req_headers["X-DoodDown-Exit-IP"] = exit_ip
                else:
                    self.db.emit_event(
                        f"[{slot.worker_id}] เปิดใช้ Proxy แต่ไม่พบโหนดที่พร้อมใช้ — สลับเป็น Direct Egress",
                        category="proxy",
                        level="warn",
                        worker_id=slot.worker_id,
                        job_id=job.job_id,
                    )

            # Gate 4: SafeHttpClient Fetch (SSRF + Redirect + Decompression Bomb Protected)
            resp = self._http_client.get(
                job.url,
                headers=req_headers,
                proxy_url=(selected_proxy["url"] if (selected_proxy and not is_sandbox) else None),
            )

            # Check transparent proxy captive-portal poisoning
            if selected_proxy and is_bad_proxy_payload(
                resp.content, expects_json=(job.job_kind == "json")
            ):
                self.proxy_mgr.record_failure(selected_proxy["url"], reason="captive-portal HTML payload")
                raise RuntimeError("Proxy returned poisoned HTML payload instead of expected content")

            # Gate 5: Anti-Bot & Status Classification
            anti_bot_hits = detect_anti_bot_signals(resp.text)
            if anti_bot_hits or resp.status_code >= 400:
                classified = classify_http_status(
                    resp.status_code, resp.headers, anti_bot_signals=anti_bot_hits
                )
                if classified.category == ErrorCategory.RATE_LIMIT:
                    if selected_proxy and not is_sandbox:
                        self.proxy_mgr.record_failure(selected_proxy["url"], reason="HTTP 429")
                    bp_delay = self.rate_limiter.record_backpressure(
                        limiter_key, retry_after_s=classified.retry_after_seconds
                    )
                    if job.attempt_count < job.max_attempts:
                        delay = calculate_retry_delay(job.attempt_count, classified)
                        self.queue_mgr.complete_job(
                            job_id=job.job_id,
                            lease_token=job.lease_token,
                            fence_token=job.fence_token,
                            new_status="deferred",
                            http_status=resp.status_code,
                            proxy_used=proxy_display,
                            exit_ip=exit_ip or "direct",
                            latency_ms=resp.elapsed_ms,
                            error_category=classified.category.value,
                            error_message=classified.reason,
                            defer_seconds=delay,
                            rate_limited_hit=True,
                        )
                        self.db.emit_event(
                            f"[{slot.worker_id}] HTTP 429 บน {job.url} (Exit: {exit_ip or 'Direct IP'}) → Defer {delay}s (Backpressure {bp_delay}s)",
                            category="rate_limit",
                            level="warn",
                            worker_id=slot.worker_id,
                            job_id=job.job_id,
                        )
                        return False

                if classified.retryable and job.attempt_count < job.max_attempts:
                    delay = calculate_retry_delay(job.attempt_count, classified)
                    self.queue_mgr.complete_job(
                        job_id=job.job_id,
                        lease_token=job.lease_token,
                        fence_token=job.fence_token,
                        new_status="deferred",
                        http_status=resp.status_code,
                        proxy_used=proxy_display,
                        exit_ip=exit_ip or "direct",
                        latency_ms=resp.elapsed_ms,
                        error_category=classified.category.value,
                        error_message=classified.reason,
                        defer_seconds=delay,
                    )
                    self.db.emit_event(
                        f"[{slot.worker_id}] HTTP {resp.status_code} ({classified.category}) บน {job.url} → Retry ครั้งที่ {job.attempt_count}/{job.max_attempts} ใน {delay}s",
                        category="retry",
                        level="warn",
                        worker_id=slot.worker_id,
                        job_id=job.job_id,
                    )
                    return False

                terminal = "blocked" if classified.category == ErrorCategory.BLOCKED else "failed"
                self.queue_mgr.complete_job(
                    job_id=job.job_id,
                    lease_token=job.lease_token,
                    fence_token=job.fence_token,
                    new_status=terminal,
                    http_status=resp.status_code,
                    proxy_used=proxy_display,
                    exit_ip=exit_ip or "direct",
                    latency_ms=resp.elapsed_ms,
                    error_category=classified.category.value,
                    error_message=classified.reason,
                    rate_limited_hit=(resp.status_code == 429),
                )
                self.db.emit_event(
                    f"[{slot.worker_id}] {terminal.upper()} {job.url} — {classified.reason}",
                    category="antibot" if terminal == "blocked" else "error",
                    level="error" if terminal == "failed" else "warn",
                    worker_id=slot.worker_id,
                    job_id=job.job_id,
                )
                return False

            # Success HTTP 2xx!
            self.rate_limiter.record_success(limiter_key)
            if selected_proxy:
                self.proxy_mgr.record_success(selected_proxy["url"], latency_ms=resp.elapsed_ms)

            # Gate 6: Multi-Layer Extraction & Discovery Fan-Out
            discovered_count = self._extract_and_persist(slot, job, resp.text, resp.url, len(resp.content))

            self.queue_mgr.complete_job(
                job_id=job.job_id,
                lease_token=job.lease_token,
                fence_token=job.fence_token,
                new_status="succeeded",
                http_status=resp.status_code,
                proxy_used=proxy_display or "direct",
                exit_ip=exit_ip or "direct",
                latency_ms=resp.elapsed_ms,
            )
            via_str = f"ผ่าน Proxy {exit_ip}" if exit_ip else "Direct IP"
            extra = f" + แตกงานลูก {discovered_count} ลิงก์" if discovered_count else ""
            self.db.emit_event(
                f"[{slot.worker_id}] สำเร็จ HTTP {resp.status_code} ({resp.elapsed_ms}ms, {via_str}) → {job.url}{extra}",
                category="crawl",
                level="success",
                worker_id=slot.worker_id,
                job_id=job.job_id,
            )
            return True

        except Exception as exc:
            if selected_proxy and not is_sandbox:
                self.proxy_mgr.record_failure(selected_proxy["url"], reason=type(exc).__name__)
            classified = classify_exception(exc)
            if classified.retryable and job.attempt_count < job.max_attempts:
                delay = calculate_retry_delay(job.attempt_count, classified)
                self.queue_mgr.complete_job(
                    job_id=job.job_id,
                    lease_token=job.lease_token,
                    fence_token=job.fence_token,
                    new_status="deferred",
                    proxy_used=proxy_display,
                    exit_ip=exit_ip or "direct",
                    error_category=classified.category.value,
                    error_message=classified.reason,
                    defer_seconds=delay,
                )
                self.db.emit_event(
                    f"[{slot.worker_id}] เกิดปัญหาชั่วคราวบน {job.url} → Retry ใน {delay}s ({classified.reason[:120]})",
                    category="retry",
                    level="warn",
                    worker_id=slot.worker_id,
                    job_id=job.job_id,
                )
                return False

            self.queue_mgr.complete_job(
                job_id=job.job_id,
                lease_token=job.lease_token,
                fence_token=job.fence_token,
                new_status="failed",
                proxy_used=proxy_display,
                exit_ip=exit_ip or "direct",
                error_category=classified.category.value,
                error_message=classified.reason,
            )
            self.db.emit_event(
                f"[{slot.worker_id}] ล้มเหลวถาวร {job.url} — {classified.reason[:140]}",
                category="error",
                level="error",
                worker_id=slot.worker_id,
                job_id=job.job_id,
            )
            return False

        finally:
            self.rate_limiter.release(
                limiter_key,
                profile_override=job.noise_profile,
                extra_cooldown_s=extra_cooldown,
            )

    def _extract_and_persist(
        self,
        slot: _WorkerSlot,
        job: ClaimedJob,
        body_text: str,
        final_url: str,
        bytes_size: int,
    ) -> int:
        """Run the right parser (RSS/Atom, Sitemap, Discover+Pagination, or Article/Table) and enqueue child links."""
        discovered_enqueued = 0
        max_follow = int(job.payload.get("max_follow", 12))
        follow_pagination = bool(job.payload.get("follow_pagination", False))
        css_selector = job.payload.get("css_selector")

        if job.job_kind == "rss":
            items = parse_rss_or_atom(body_text, base_url=final_url)[:max_follow]
            for it in items:
                _, created = self.queue_mgr.enqueue_job(
                    run_id=job.run_id,
                    url=it.url,
                    source_key=job.source_key,
                    job_kind="fetch",
                    queue_name=job.queue_name,
                    payload={"parent_job_id": job.job_id, "css_selector": css_selector},
                )
                if created:
                    discovered_enqueued += 1
            return discovered_enqueued

        if job.job_kind == "sitemap":
            items = parse_sitemap_xml(body_text, base_url=final_url)[:max_follow]
            for it in items:
                _, created = self.queue_mgr.enqueue_job(
                    run_id=job.run_id,
                    url=it.url,
                    source_key=job.source_key,
                    job_kind=it.kind,
                    queue_name=job.queue_name,
                    payload={"parent_job_id": job.job_id, "css_selector": css_selector},
                )
                if created:
                    discovered_enqueued += 1
            return discovered_enqueued

        doc = extract_html_document(
            body_text,
            final_url,
            css_selector=css_selector,
            record_type="table" if job.job_kind == "table" else "article",
        )

        if job.job_kind == "discover":
            for it in doc.discovered_items[:max_follow]:
                _, created = self.queue_mgr.enqueue_job(
                    run_id=job.run_id,
                    url=it.url,
                    source_key=job.source_key,
                    job_kind="fetch",
                    queue_name=job.queue_name,
                    payload={"parent_job_id": job.job_id, "css_selector": css_selector},
                )
                if created:
                    discovered_enqueued += 1

            if follow_pagination and doc.next_page_url:
                depth = int(job.payload.get("page_depth", 1))
                max_pages = int(job.payload.get("max_pages", 4))
                if depth < max_pages:
                    _, created = self.queue_mgr.enqueue_job(
                        run_id=job.run_id,
                        url=doc.next_page_url,
                        source_key=job.source_key,
                        job_kind="discover",
                        queue_name=job.queue_name,
                        payload={
                            "follow_pagination": True,
                            "page_depth": depth + 1,
                            "max_pages": max_pages,
                            "max_follow": max_follow,
                            "css_selector": css_selector,
                        },
                    )
                    if created:
                        discovered_enqueued += 1

            # Also save summary record for the listing page if it contained structured cards
            if doc.structured.get("cards"):
                self.queue_mgr.save_record(
                    run_id=job.run_id,
                    job_id=job.job_id,
                    source_key=job.source_key,
                    url=doc.url,
                    record_type="listing_page",
                    title=doc.title,
                    author=doc.author,
                    published_at=doc.published_at,
                    summary=f"พบรายการอสังหาฯ {len(doc.structured['cards'])} รายการในหน้านี้",
                    full_text=doc.full_text,
                    structured=doc.structured,
                    links=doc.links,
                    content_sha256=doc.content_hash,
                    bytes_size=bytes_size,
                    completeness=doc.completeness,
                    warnings=doc.warnings,
                )
            return discovered_enqueued

        # Normal content extraction (`fetch` or `table`)
        _, is_dup = self.queue_mgr.save_record(
            run_id=job.run_id,
            job_id=job.job_id,
            source_key=job.source_key,
            url=doc.url,
            record_type=doc.record_type,
            title=doc.title,
            author=doc.author,
            published_at=doc.published_at,
            summary=doc.summary,
            full_text=doc.full_text,
            structured=doc.structured,
            links=doc.links,
            content_sha256=doc.content_hash,
            bytes_size=bytes_size,
            completeness=doc.completeness,
            warnings=doc.warnings,
        )
        if is_dup:
            self.db.emit_event(
                f"[{slot.worker_id}] SHA-256 Dedup: เนื้อหาซ้ำกับรายการเดิม — ข้ามการบันทึกซ้ำ ({doc.url})",
                category="dedup",
                level="info",
                worker_id=slot.worker_id,
                job_id=job.job_id,
            )
        return discovered_enqueued

    def list_workers(self) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            rows = conn.execute("SELECT * FROM workers ORDER BY slot_index ASC").fetchall()
        return [dict(r) for r in rows]
