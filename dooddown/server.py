"""FastAPI Control Plane, REST API, Live Telemetry Stream & Static UI for DoodDown Studio."""

from __future__ import annotations

import asyncio
import csv
import io
import json
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from dooddown import __version__
from dooddown.config import AppSettings, DOCS_DIR, NOISE_PROFILES, PROJECT_LINEAGE, WEB_DIR
from dooddown.database import Database
from dooddown.job_queue import JobQueueManager
from dooddown.proxy_pool import ProxyPoolManager, verify_proxy
from dooddown.rate_limiter import RateLimiter, extract_domain
from dooddown.robots_gate import RobotsGate
from dooddown.sandbox_site import get_sandbox_stats, reset_sandbox_state, router as sandbox_router
from dooddown.security import BrowserSubrequestGuard, SSRFError, validate_url_ssrf
from dooddown.worker import CrawlerWorkerPool


class CrawlSubmitRequest(BaseModel):
    name: str = Field(default="Custom Crawl Mission", max_length=160)
    urls: list[str] = Field(min_length=1, max_length=50)
    job_kind: Literal["fetch", "discover", "rss", "sitemap", "table"] = "fetch"
    queue_name: Literal["daily", "workshop", "backfill"] = "workshop"
    use_proxy: bool = False
    noise_profile: Literal["quiet", "balanced", "aggressive"] = "balanced"
    robots_policy: Literal["enforce", "advisory", "ignore"] = "enforce"
    follow_pagination: bool = False
    max_pages: int = Field(default=3, ge=1, le=10)
    max_follow: int = Field(default=10, ge=1, le=30)
    css_selector: str | None = Field(default=None, max_length=200)


class WorkshopScenarioRequest(BaseModel):
    scenario: Literal[
        "rss_news",
        "property_pagination",
        "sec_table",
        "rate_limit_direct",
        "rate_limit_proxy",
        "flaky_retry",
        "waf_and_robots",
        "tor_onion_lab",
        "tor_direct_blocked",
    ]


class CustomProxiesRequest(BaseModel):
    proxies: list[str] = Field(min_length=1, max_length=100)
    verify: bool = True
    is_trusted: bool = True


class ScaleWorkersRequest(BaseModel):
    count: int = Field(ge=1, le=8)


class NoiseProfileRequest(BaseModel):
    profile: Literal["quiet", "balanced", "aggressive"]


class SecurityCheckRequest(BaseModel):
    url: str
    resource_type: str = "document"


class AppRuntime:
    """Holds all live runtime components so tests and uvicorn share the exact same wiring."""

    def __init__(self, settings: AppSettings | None = None, *, auto_start_workers: bool = True) -> None:
        self.settings = settings or AppSettings()
        self.db = Database(self.settings.db_path)
        self.queue_mgr = JobQueueManager(self.db, lease_duration_s=self.settings.lease_duration_seconds)
        self.proxy_mgr = ProxyPoolManager(self.db)
        self.rate_limiter = RateLimiter(profile_name=self.settings.default_noise_profile)
        self.robots_gate = RobotsGate(
            product_token="DoodDownBot", sandbox_origin=self.settings.sandbox_origin
        )
        self.worker_pool = CrawlerWorkerPool(
            settings=self.settings,
            db=self.db,
            queue_mgr=self.queue_mgr,
            proxy_mgr=self.proxy_mgr,
            rate_limiter=self.rate_limiter,
            robots_gate=self.robots_gate,
        )
        self.auto_start_workers = auto_start_workers


def create_app(
    settings: AppSettings | None = None,
    *,
    auto_start_workers: bool = True,
) -> FastAPI:
    rt = AppRuntime(settings=settings, auto_start_workers=auto_start_workers)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # Pre-seed sandbox virtual proxies if pool is empty so classroom demos work immediately!
        if rt.proxy_mgr.stats()["total"] == 0:
            rt.proxy_mgr.seed_sandbox_proxies()
        if rt.auto_start_workers:
            rt.worker_pool.start()
        yield
        rt.worker_pool.shutdown()

    app = FastAPI(
        title="DoodDown (มหาเวทย์ดูดดาว) — Unified Web Extraction Studio",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.rt = rt

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Mount Classroom Sandbox Websites at /sandbox/*
    app.include_router(sandbox_router)

    # Mount static web UI & docs assets
    if WEB_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")
    if DOCS_DIR.exists():
        app.mount("/docs-files", StaticFiles(directory=str(DOCS_DIR)), name="docs-files")

    @app.get("/", include_in_schema=False)
    def root_index():
        index_path = WEB_DIR / "index.html"
        if index_path.exists():
            return FileResponse(str(index_path))
        return JSONResponse({"app": "DoodDown", "version": __version__, "status": "ok"})

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "app": "DoodDown (มหาเวทย์ดูดดาว)",
            "version": __version__,
            "sandbox_origin": rt.settings.sandbox_origin,
        }

    @app.get("/api/overview")
    def overview() -> dict[str, Any]:
        return {
            "version": __version__,
            "paused": rt.worker_pool.is_paused,
            "workers": rt.worker_pool.list_workers(),
            "queue": rt.queue_mgr.queue_summary(),
            "proxy_stats": rt.proxy_mgr.stats(),
            "rate_limiter": rt.rate_limiter.snapshot(),
            "sandbox_stats": get_sandbox_stats(),
            "runs": rt.queue_mgr.list_runs(limit=12),
            "jobs": rt.queue_mgr.list_jobs(limit=60),
            "events": rt.db.list_events(limit=60),
            "noise_profiles": {
                k: {
                    "name": v.name,
                    "label_th": v.label_th,
                    "rps_per_host": v.rps_per_host,
                    "max_per_host": v.max_per_host,
                    "max_global": v.max_global,
                    "min_delay_ms": v.min_delay_ms,
                    "jitter_ms": v.jitter_ms,
                    "description_th": v.description_th,
                }
                for k, v in NOISE_PROFILES.items()
            },
        }

    @app.get("/api/lineage")
    def get_lineage() -> dict[str, Any]:
        return {"projects": PROJECT_LINEAGE}

    # --- Crawl Submission & Classroom Scenarios ---
    @app.post("/api/crawl")
    def submit_crawl(req: CrawlSubmitRequest) -> dict[str, Any]:
        run = rt.queue_mgr.create_run(
            req.name,
            queue_name=req.queue_name,
            use_proxy=req.use_proxy,
            noise_profile=req.noise_profile,
            robots_policy=req.robots_policy,
        )
        enqueued = 0
        for raw_url in req.urls:
            u = raw_url.strip()
            if not u:
                continue
            _, created = rt.queue_mgr.enqueue_job(
                run_id=run["run_id"],
                url=u,
                source_key=extract_domain(u),
                job_kind=req.job_kind,
                queue_name=req.queue_name,
                payload={
                    "follow_pagination": req.follow_pagination,
                    "max_pages": req.max_pages,
                    "max_follow": req.max_follow,
                    "css_selector": req.css_selector,
                },
            )
            if created:
                enqueued += 1
        rt.db.emit_event(
            f"สร้างภารกิจ '{req.name}' ({enqueued} งาน | โหมด={req.job_kind} | Proxy={'เปิด' if req.use_proxy else 'ปิด'})",
            category="mission",
            level="info",
        )
        return {"run": rt.queue_mgr.get_run(run["run_id"]), "enqueued": enqueued}

    @app.post("/api/workshop/scenario")
    def run_workshop_scenario(req: WorkshopScenarioRequest) -> dict[str, Any]:
        base = rt.settings.sandbox_origin
        sc = req.scenario

        if sc == "rss_news":
            run = rt.queue_mgr.create_run(
                "Lab 1: RSS Discovery → JSON-LD News Extraction (NewsSweeper Pattern)",
                queue_name="daily",
                use_proxy=False,
                noise_profile="balanced",
                robots_policy="enforce",
            )
            rt.queue_mgr.enqueue_job(
                run_id=run["run_id"],
                url=f"{base}/sandbox/news/rss.xml",
                source_key="sandbox-news",
                job_kind="rss",
                queue_name="daily",
                payload={"max_follow": 10},
            )
        elif sc == "property_pagination":
            run = rt.queue_mgr.create_run(
                "Lab 2: Multi-Page Property Crawl & Dedup (Bestland Pattern)",
                queue_name="workshop",
                use_proxy=True,
                noise_profile="balanced",
                robots_policy="enforce",
            )
            rt.queue_mgr.enqueue_job(
                run_id=run["run_id"],
                url=f"{base}/sandbox/properties?page=1",
                source_key="sandbox-properties",
                job_kind="discover",
                queue_name="workshop",
                payload={"follow_pagination": True, "max_pages": 3, "max_follow": 10},
            )
        elif sc == "sec_table":
            run = rt.queue_mgr.create_run(
                "Lab 3: SEC Form 59 HTML Table & พ.ศ.→ค.ศ. Normalization (Billionaire Pattern)",
                queue_name="daily",
                use_proxy=False,
                noise_profile="quiet",
                robots_policy="enforce",
            )
            rt.queue_mgr.enqueue_job(
                run_id=run["run_id"],
                url=f"{base}/sandbox/sec-filings",
                source_key="sandbox-sec",
                job_kind="table",
                queue_name="daily",
            )
        elif sc == "rate_limit_direct":
            reset_sandbox_state()
            rt.rate_limiter.reset()
            run = rt.queue_mgr.create_run(
                "Lab 4A: ยิงตรงไม่ใช้ Proxy (Direct IP vs Strict 429 Rate Limit)",
                queue_name="workshop",
                use_proxy=False,
                noise_profile="aggressive",
                robots_policy="enforce",
            )
            for i in range(1, 7):
                rt.queue_mgr.enqueue_job(
                    run_id=run["run_id"],
                    url=f"{base}/sandbox/rate-limited?item={i}",
                    source_key="sandbox-ratelimit-direct",
                    job_kind="fetch",
                    queue_name="workshop",
                    max_attempts=2,
                )
        elif sc == "rate_limit_proxy":
            reset_sandbox_state()
            rt.rate_limiter.reset()
            if rt.proxy_mgr.stats()["active_sandbox"] < 4:
                rt.proxy_mgr.seed_sandbox_proxies()
            run = rt.queue_mgr.create_run(
                "Lab 4B: เปิดใช้ Dynamic Proxy Pool หมุน 6 Exit IP ทะลุ Rate Limit อย่างสุภาพ!",
                queue_name="workshop",
                use_proxy=True,
                noise_profile="aggressive",
                robots_policy="enforce",
            )
            for i in range(1, 9):
                rt.queue_mgr.enqueue_job(
                    run_id=run["run_id"],
                    url=f"{base}/sandbox/rate-limited?item={i}",
                    source_key="sandbox-ratelimit-proxy",
                    job_kind="fetch",
                    queue_name="workshop",
                    max_attempts=3,
                )
        elif sc == "flaky_retry":
            reset_sandbox_state()
            run = rt.queue_mgr.create_run(
                "Lab 5: เซิร์ฟเวอร์สะดุด HTTP 503 → Worker กู้คืนด้วย Exponential Backoff",
                queue_name="backfill",
                use_proxy=False,
                noise_profile="balanced",
                robots_policy="enforce",
            )
            for i in range(1, 5):
                rt.queue_mgr.enqueue_job(
                    run_id=run["run_id"],
                    url=f"{base}/sandbox/flaky?item={i}",
                    source_key="sandbox-flaky",
                    job_kind="fetch",
                    queue_name="backfill",
                    max_attempts=3,
                )
        elif sc == "waf_and_robots":
            run = rt.queue_mgr.create_run(
                "Lab 6: เกราะจริยธรรม — Cloudflare WAF Gate & RFC 9309 robots.txt Disallow",
                queue_name="workshop",
                use_proxy=False,
                noise_profile="quiet",
                robots_policy="enforce",
            )
            rt.queue_mgr.enqueue_job(
                run_id=run["run_id"],
                url=f"{base}/sandbox/waf-gate",
                source_key="sandbox-waf",
                job_kind="fetch",
                queue_name="workshop",
            )
            rt.queue_mgr.enqueue_job(
                run_id=run["run_id"],
                url=f"{base}/sandbox/private-admin",
                source_key="sandbox-robots",
                job_kind="fetch",
                queue_name="workshop",
            )
            rt.queue_mgr.enqueue_job(
                run_id=run["run_id"],
                url="http://169.254.169.254/latest/meta-data/",
                source_key="ssrf-attack-demo",
                job_kind="fetch",
                queue_name="workshop",
            )
        elif sc == "tor_onion_lab":
            run = rt.queue_mgr.create_run(
                "Lab 7A: ดึงข้อมูลผ่าน TOR 3-Hop Onion Circuit (socks5h://9050) + ทดสอบ Exit Block & .onion",
                queue_name="workshop",
                use_proxy=True,
                noise_profile="quiet",
                robots_policy="enforce",
            )
            for i in range(1, 4):
                rt.queue_mgr.enqueue_job(
                    run_id=run["run_id"],
                    url=f"{base}/sandbox/tor-check?item={i}",
                    source_key="sandbox-tor-circuit",
                    job_kind="fetch",
                    queue_name="workshop",
                    max_attempts=1,
                )
            rt.queue_mgr.enqueue_job(
                run_id=run["run_id"],
                url=f"{base}/sandbox/tor-onion-intel?item=1",
                source_key="sandbox-tor-onion",
                job_kind="fetch",
                queue_name="workshop",
                max_attempts=1,
            )
        elif sc == "tor_direct_blocked":
            run = rt.queue_mgr.create_run(
                "Lab 7B: ยิงตรงเข้าแหล่ง OSINT/.onion โดยไม่ผ่าน TOR (เทียบความต่าง Direct vs TOR)",
                queue_name="workshop",
                use_proxy=False,
                noise_profile="quiet",
                robots_policy="enforce",
            )
            rt.queue_mgr.enqueue_job(
                run_id=run["run_id"],
                url=f"{base}/sandbox/tor-check?item=99",
                source_key="sandbox-direct-compare",
                job_kind="fetch",
                queue_name="workshop",
                max_attempts=1,
            )
            rt.queue_mgr.enqueue_job(
                run_id=run["run_id"],
                url=f"{base}/sandbox/tor-onion-intel?item=2",
                source_key="sandbox-direct-compare",
                job_kind="fetch",
                queue_name="workshop",
                max_attempts=1,
            )

        rt.db.emit_event(f"เริ่ม Classroom Workshop Scenario: {sc}", category="mission", level="info")
        return {"run": rt.queue_mgr.get_run(run["run_id"]), "scenario": sc}

    # --- Worker Controls ---
    @app.post("/api/workers/pause")
    def pause_workers() -> dict[str, Any]:
        rt.worker_pool.pause()
        return {"paused": True}

    @app.post("/api/workers/resume")
    def resume_workers() -> dict[str, Any]:
        rt.worker_pool.resume()
        return {"paused": False}

    @app.post("/api/workers/stop")
    def stop_workers() -> dict[str, Any]:
        cancelled = rt.worker_pool.stop_and_drain()
        return {"cancelled": cancelled}

    @app.post("/api/workers/scale")
    def scale_workers(req: ScaleWorkersRequest) -> dict[str, Any]:
        count = rt.worker_pool.scale(req.count)
        return {"worker_count": count, "workers": rt.worker_pool.list_workers()}

    @app.post("/api/jobs/repair-failed")
    def repair_failed(run_id: str | None = None) -> dict[str, Any]:
        repaired = rt.queue_mgr.repair_failed_jobs(run_id=run_id)
        rt.db.emit_event(f"สั่ง Repair Failed Jobs → นำกลับเข้าคิว {repaired} รายการ", category="worker")
        return {"repaired": repaired}

    @app.post("/api/rate-limiter/profile")
    def set_noise_profile(req: NoiseProfileRequest) -> dict[str, Any]:
        prof = rt.rate_limiter.set_profile(req.profile)
        rt.db.emit_event(f"เปลี่ยน Egress Noise Profile เป็น {prof.label_th}", category="rate_limit")
        return {"profile": prof.name, "label_th": prof.label_th}

    # --- Proxy Pool API ---
    @app.get("/api/proxies")
    def list_proxies() -> dict[str, Any]:
        return {"stats": rt.proxy_mgr.stats(), "proxies": rt.proxy_mgr.list_proxies()}

    @app.post("/api/proxies/seed-sandbox")
    def seed_sandbox_proxies() -> dict[str, Any]:
        proxies = rt.proxy_mgr.seed_sandbox_proxies()
        return {"stats": rt.proxy_mgr.stats(), "proxies": proxies}

    @app.post("/api/proxies/custom")
    def add_custom_proxies(req: CustomProxiesRequest) -> dict[str, Any]:
        res = rt.proxy_mgr.add_custom_proxies(
            req.proxies, verify=req.verify, is_trusted=req.is_trusted
        )
        return {**res, "stats": rt.proxy_mgr.stats()}

    @app.post("/api/proxies/discover")
    def discover_public_proxies(needed: int = Query(default=6, ge=1, le=20)) -> dict[str, Any]:
        res = rt.proxy_mgr.discover_public_proxies(needed_count=needed)
        return {**res, "stats": rt.proxy_mgr.stats()}

    @app.post("/api/proxies/health-check")
    def health_check_proxies() -> dict[str, Any]:
        res = rt.proxy_mgr.health_check_all()
        return {**res, "stats": rt.proxy_mgr.stats()}

    @app.delete("/api/proxies/{proxy_id}")
    def delete_proxy(proxy_id: str) -> dict[str, Any]:
        ok = rt.proxy_mgr.delete_proxy(proxy_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Proxy not found")
        return {"deleted": True}

    @app.post("/api/proxies/test-one")
    def test_single_proxy(proxy_url: str = Query(...)) -> dict[str, Any]:
        res = verify_proxy(proxy_url)
        return {
            "is_valid": res.is_valid,
            "latency_ms": res.latency_ms,
            "exit_ip": res.exit_ip,
            "country": res.country,
            "status_code": res.status_code,
            "error": res.error,
        }

    # --- Extracted Records & Export ---
    @app.get("/api/records")
    def list_records(run_id: str | None = None, limit: int = Query(default=60, ge=1, le=200)) -> dict[str, Any]:
        return {"records": rt.queue_mgr.list_records(run_id=run_id, limit=limit)}

    @app.get("/api/records/export.csv")
    def export_records_csv(run_id: str | None = None) -> StreamingResponse:
        records = rt.queue_mgr.list_records(run_id=run_id, limit=500)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["record_id", "source_key", "record_type", "title", "url", "author", "published_at", "completeness", "content_sha256", "summary"])
        for r in records:
            writer.writerow([
                r["record_id"], r["source_key"], r["record_type"], r["title"], r["url"],
                r["author"] or "", r["published_at"] or "", r["completeness"],
                r["content_sha256"], (r["summary"] or "").replace("\n", " "),
            ])
        buf.seek(0)
        return StreamingResponse(
            iter([buf.getvalue().encode("utf-8-sig")]),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=dooddown_records.csv"},
        )

    @app.get("/api/records/export.json")
    def export_records_json(run_id: str | None = None) -> JSONResponse:
        return JSONResponse(
            content={"records": rt.queue_mgr.list_records(run_id=run_id, limit=500)},
            headers={"Content-Disposition": "attachment; filename=dooddown_records.json"},
        )

    # --- Interactive Security Guard Playground (SSRF + Browser Subrequest Guard) ---
    @app.post("/api/security/check")
    def check_security_url(req: SecurityCheckRequest) -> dict[str, Any]:
        guard = BrowserSubrequestGuard(disallow_private_network=True)
        browser_ok, browser_reason = guard.check_subrequest(req.url, req.resource_type)
        try:
            _, ips = validate_url_ssrf(
                req.url, resolve_dns=True, sandbox_origin=rt.settings.sandbox_origin
            )
            ssrf_ok, ssrf_msg = True, f"Allowed (resolved IPs: {', '.join(ips[:4])})"
        except SSRFError as exc:
            ssrf_ok, ssrf_msg = False, str(exc)
        robots_ok, robots_reason, delay = rt.robots_gate.check(req.url, policy="enforce")
        return {
            "url": req.url,
            "ssrf_allowed": ssrf_ok,
            "ssrf_reason": ssrf_msg,
            "browser_subrequest_allowed": browser_ok,
            "browser_subrequest_reason": browser_reason or "allowed",
            "robots_allowed": robots_ok,
            "robots_reason": robots_reason,
            "crawl_delay": delay,
        }

    # --- Real-time SSE Event Stream ---
    @app.get("/api/events/stream")
    async def stream_events():
        async def gen():
            last_id = 0
            initial = rt.db.list_events(limit=30)
            if initial:
                last_id = initial[-1]["event_id"]
                yield f"data: {json.dumps({'type': 'init', 'events': initial}, ensure_ascii=False)}\n\n"
            while True:
                await asyncio.sleep(1.0)
                newer = rt.db.list_events(limit=30, after_id=last_id)
                if newer:
                    last_id = newer[-1]["event_id"]
                    yield f"data: {json.dumps({'type': 'events', 'events': newer}, ensure_ascii=False)}\n\n"
                else:
                    yield ": keep-alive\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream")

    return app


app = create_app()
