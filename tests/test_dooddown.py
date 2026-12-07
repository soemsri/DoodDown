"""Comprehensive unit and end-to-end integration test suite for DoodDown (มหาเวทย์ดูดดาว)."""

from __future__ import annotations

import gzip
import socket
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import uvicorn

from dooddown.config import AppSettings
from dooddown.database import Database
from dooddown.extractors import (
    XXESecurityError,
    content_sha256,
    detect_anti_bot_signals,
    extract_html_document,
    parse_rss_or_atom,
    parse_sitemap_xml,
    parse_thai_date,
)
from dooddown.job_queue import FencingTokenError, JobQueueManager
from dooddown.proxy_pool import (
    ProxyPoolManager,
    ProxyVerificationResult,
    is_bad_proxy_payload,
    mask_proxy_url,
    parse_proxy_candidate,
)
from dooddown.rate_limiter import RateLimiter
from dooddown.retry_policy import ErrorCategory, calculate_retry_delay, classify_http_status
from dooddown.robots_gate import is_url_allowed
from dooddown.security import (
    BrowserSubrequestGuard,
    DecompressionBombError,
    ResponseTooLargeError,
    SSRFError,
    SafeHttpClient,
    validate_url_ssrf,
)
from dooddown.server import create_app


# --- 1. Security & SSRF Tests ---
def test_ssrf_blocks_private_and_metadata_ips():
    for bad in [
        "http://127.0.0.1:5432/",
        "http://localhost/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/internal",
        "http://192.168.1.1/router",
        "http://[::ffff:127.0.0.1]/secret",
        "file:///etc/passwd",
        "javascript:alert(1)",
    ]:
        with pytest.raises(SSRFError):
            validate_url_ssrf(bad, resolve_dns=True, sandbox_origin="http://127.0.0.1:5678")

    # Explicitly scoped classroom sandbox path IS allowed, while non-sandbox path on same host is BLOCKED
    url, ips = validate_url_ssrf(
        "http://127.0.0.1:5678/sandbox/news/rss.xml",
        resolve_dns=True,
        sandbox_origin="http://127.0.0.1:5678",
    )
    assert ips == ["127.0.0.1"]
    with pytest.raises(SSRFError):
        validate_url_ssrf(
            "http://127.0.0.1:5678/api/overview",
            resolve_dns=True,
            sandbox_origin="http://127.0.0.1:5678",
        )


def test_decompression_bomb_and_size_cap():
    bomb_plain = b"A" * (200 * 1024)  # 200 KB of identical bytes -> compresses to < 400 bytes (>500:1 ratio!)
    bomb_gzip = gzip.compress(bomb_plain)

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Encoding": "gzip", "Content-Type": "text/html"},
            stream=httpx.ByteStream(bomb_gzip),
        )

    client = SafeHttpClient(transport=httpx.MockTransport(handler))
    with pytest.raises(DecompressionBombError):
        client.get("https://example.com/bomb")

    def big_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=httpx.ByteStream(b"x" * 4096))

    small_cap = SafeHttpClient(max_response_bytes=1024, transport=httpx.MockTransport(big_handler))
    with pytest.raises(ResponseTooLargeError):
        small_cap.get("https://example.com/huge")


def test_browser_subrequest_guard():
    guard = BrowserSubrequestGuard(disallow_private_network=True)
    ok, reason = guard.check_subrequest("https://cdn.example.com/photo.jpg", "image")
    assert not ok and "blocked_resource_type:image" in (reason or "")
    ok, reason = guard.check_subrequest("https://fonts.example.com/noto.woff2", "font")
    assert not ok and "blocked_resource_type:font" in (reason or "")
    ok, reason = guard.check_subrequest("http://169.254.169.254/latest/", "xhr")
    assert not ok and "ssrf_blocked" in (reason or "")


# --- 2. RFC 9309 robots.txt Tests ---
def test_rfc9309_robots_longest_match_and_allow_tiebreak():
    robots = """
    User-agent: *
    Disallow: /private/
    Allow: /private/public-page
    Disallow: /search?
    Disallow: /*.pdf$
    """
    assert is_url_allowed("ok", robots, "DoodDownBot/1.0", "https://ex.com/news")[0] is True
    assert is_url_allowed("ok", robots, "DoodDownBot/1.0", "https://ex.com/private/secret")[0] is False
    assert is_url_allowed("ok", robots, "DoodDownBot/1.0", "https://ex.com/private/public-page")[0] is True
    assert is_url_allowed("ok", robots, "DoodDownBot/1.0", "https://ex.com/report.pdf")[0] is False
    assert is_url_allowed("unavailable", None, "DoodDownBot/1.0", "https://ex.com/any")[0] is True
    assert is_url_allowed("unreachable", None, "DoodDownBot/1.0", "https://ex.com/any")[0] is False


# --- 3. Proxy Pool Tests ---
def test_proxy_parsing_masking_and_rotation(tmp_path: Path):
    p = parse_proxy_candidate("socks5://alice:secret123@203.150.10.20:1080")
    assert p is not None
    assert p.url == "socks5h://alice:secret123@203.150.10.20:1080"
    assert mask_proxy_url(p.url) == "socks5h://***:***@203.150.10.20:1080"
    assert parse_proxy_candidate("192.168.1.10:8080", require_public_ip=True) is None
    assert is_bad_proxy_payload(b"<!DOCTYPE html><html>Captive Portal</html>", expects_json=True) is True
    assert is_bad_proxy_payload(b'{"ok": true}', expects_json=True) is False

    db = Database(tmp_path / "proxy_test.db")
    pm = ProxyPoolManager(db, max_fails=2, cooldown_seconds=60)
    pm.add_custom_proxies(
        ["http://1.1.1.1:8080", "http://8.8.8.8:8080"],
        verify=True,
        verifier=lambda u: ProxyVerificationResult(
            is_valid=True,
            latency_ms=40.0 if "1.1.1.1" in u else 90.0,
            exit_ip="1.1.1.1" if "1.1.1.1" in u else "8.8.8.8",
            country="TH",
            status_code=200,
        ),
    )
    first = pm.get_next_proxy(for_sandbox=False)
    second = pm.get_next_proxy(for_sandbox=False)
    assert first and second and first["url"] != second["url"]

    # Fail first proxy twice -> marked dead, excluded from rotation
    assert pm.record_failure(first["url"]) == "quarantined"
    assert pm.record_failure(first["url"]) == "dead"
    nxt = pm.get_next_proxy(for_sandbox=False)
    assert nxt and nxt["url"] == second["url"]


# --- 4. Retry Policy & Rate Limiter Tests ---
def test_retry_policy_and_rate_limiter():
    c403 = classify_http_status(403)
    assert c403.category == ErrorCategory.BLOCKED and c403.retryable is False

    c429 = classify_http_status(429, headers={"Retry-After": "12"})
    assert c429.category == ErrorCategory.RATE_LIMIT and c429.retryable is True
    assert c429.retry_after_seconds == 12
    assert calculate_retry_delay(1, c429, with_jitter=False) == 12.0

    c503 = classify_http_status(503)
    assert c503.category == ErrorCategory.TRANSIENT and c503.retryable is True

    rl = RateLimiter("quiet")
    ok, _, _ = rl.try_acquire("example.com")
    assert ok is True
    ok2, _, reason = rl.try_acquire("example.com")
    assert ok2 is False and reason == "domain_concurrency_cap"
    rl.release("example.com")


# --- 5. Extractors, XXE Defense & Thai Date Normalization ---
def test_extractors_xxe_and_thai_date():
    assert parse_thai_date("03/12/2569") == "2026-12-03"
    assert parse_thai_date("03/12/2026") == "2026-12-03"

    with pytest.raises(XXESecurityError):
        parse_rss_or_atom('<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe "boom">]><rss/>')

    with pytest.raises(XXESecurityError):
        parse_sitemap_xml('<?xml version="1.0"?><!DOCTYPE a><urlset/>')

    html = """
    <html><head>
      <title>Demo Page</title>
      <script type="application/ld+json">
        {"@type":"NewsArticle","headline":"ข่าวทดสอบ JSON-LD","author":{"name":"ทีมข้อมูล"}}
      </script>
    </head><body>
      <nav>เมนูลบออก</nav>
      <article>
        <p>เนื้อหาข่าวจริงที่มีความยาวเพียงพอสำหรับการสกัดข้อมูลอย่างมีคุณภาพ</p>
        <div class="ad-banner">โฆษณาที่ต้องถูกลบออก</div>
        <table><tr><th>ชื่อ</th><th>วันที่</th></tr><tr><td>ADVANC</td><td>01/12/2569</td></tr></table>
      </article>
    </body></html>
    """
    doc = extract_html_document(html, "https://news.example.com/1")
    assert doc.title == "ข่าวทดสอบ JSON-LD"
    assert doc.author == "ทีมข้อมูล"
    assert "โฆษณาที่ต้องถูกลบออก" not in doc.full_text
    assert doc.structured["tables"][0]["rows"][0]["วันที่_iso"] == "2026-12-01"
    assert len(doc.content_hash) == 64
    assert content_sha256("a   b") == content_sha256("a b")

    sigs = detect_anti_bot_signals('<div class="cf-turnstile"></div><title>Just a moment...</title>')
    assert "cloudflare_turnstile" in sigs


# --- 6. Job Queue Lease/Fence & Recovery ---
def test_job_queue_fencing_and_lease_recovery(tmp_path: Path):
    db = Database(tmp_path / "queue_test.db")
    qm = JobQueueManager(db, lease_duration_s=1)
    run = qm.create_run("Fence Test")
    j1, created = qm.enqueue_job(run_id=run["run_id"], url="https://ex.com/a", source_key="ex.com")
    j1_dup, created_dup = qm.enqueue_job(run_id=run["run_id"], url="https://ex.com/a", source_key="ex.com")
    assert created is True and created_dup is False and j1 == j1_dup

    claim1 = qm.claim_next_job("worker-01")
    assert claim1 is not None and claim1.fence_token == 2

    # Force lease expiration in DB to simulate worker-01 crashing
    past = (datetime.now(UTC) - timedelta(seconds=10)).isoformat()
    with db.transaction() as conn:
        conn.execute("UPDATE crawl_jobs SET lease_expires_at = ? WHERE job_id = ?", (past, j1))

    claim2 = qm.claim_next_job("worker-02")
    assert claim2 is not None and claim2.fence_token == 3 and claim2.lease_token != claim1.lease_token

    # Stale worker-01 tries to complete -> MUST be fenced!
    with pytest.raises(FencingTokenError):
        qm.complete_job(
            job_id=j1,
            lease_token=claim1.lease_token,
            fence_token=claim1.fence_token,
            new_status="succeeded",
        )

    # Fresh worker-02 completes cleanly
    qm.complete_job(
        job_id=j1,
        lease_token=claim2.lease_token,
        fence_token=claim2.fence_token,
        new_status="succeeded",
    )
    assert qm.get_run(run["run_id"])["status"] == "completed"


# --- 7. Full Live End-to-End Integration Test against Real Uvicorn + Sandbox Labs ---
def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_end_to_end_live_classroom_labs(tmp_path: Path):
    port = _free_port()
    settings = AppSettings(
        host="127.0.0.1",
        port=port,
        db_path=tmp_path / "e2e.db",
        default_workers=4,
    )
    app = create_app(settings=settings, auto_start_workers=True)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base = f"http://127.0.0.1:{port}"
    try:
        # Wait for server boot
        for _ in range(40):
            try:
                if httpx.get(f"{base}/api/health", timeout=1.0).status_code == 200:
                    break
            except Exception:
                time.sleep(0.15)
        else:
            pytest.fail("Server failed to boot in time")

        def wait_run_done(run_id: str, timeout_s: float = 20.0) -> dict:
            deadline = time.time() + timeout_s
            while time.time() < deadline:
                ov = httpx.get(f"{base}/api/overview", timeout=2.0).json()
                run = next((r for r in ov["runs"] if r["run_id"] == run_id), None)
                if run and run["status"] in ("completed", "stopped"):
                    return run
                time.sleep(0.3)
            pytest.fail(f"Run {run_id} did not finish within {timeout_s}s")

        # Lab 1: RSS -> 4 JSON-LD news articles
        r1 = httpx.post(f"{base}/api/workshop/scenario", json={"scenario": "rss_news"}).json()["run"]
        r1_done = wait_run_done(r1["run_id"])
        assert r1_done["succeeded_jobs"] == 5  # 1 RSS + 4 articles
        assert r1_done["records_saved"] == 4

        # Lab 3: SEC table with พ.ศ. -> ค.ศ.
        r3 = httpx.post(f"{base}/api/workshop/scenario", json={"scenario": "sec_table"}).json()["run"]
        r3_done = wait_run_done(r3["run_id"])
        assert r3_done["succeeded_jobs"] == 1
        recs3 = httpx.get(f"{base}/api/records?run_id={r3['run_id']}").json()["records"]
        assert recs3[0]["structured"]["tables"][0]["row_count"] == 4
        assert recs3[0]["structured"]["tables"][0]["rows"][0]["วันที่ทำรายการ_iso"] == "2026-12-01"

        # Lab 4A: Direct IP hits HTTP 429!
        r4a = httpx.post(f"{base}/api/workshop/scenario", json={"scenario": "rate_limit_direct"}).json()["run"]
        r4a_done = wait_run_done(r4a["run_id"], timeout_s=25.0)
        assert r4a_done["rate_limited_hits"] > 0

        # Lab 4B: Proxy Pool rotates 6 Exit IPs -> zero 429s, all 8 succeed!
        r4b = httpx.post(f"{base}/api/workshop/scenario", json={"scenario": "rate_limit_proxy"}).json()["run"]
        r4b_done = wait_run_done(r4b["run_id"], timeout_s=20.0)
        assert r4b_done["succeeded_jobs"] == 8
        assert r4b_done["rate_limited_hits"] == 0

        # Lab 5: Flaky 503 -> recovered by Worker Retry!
        r5 = httpx.post(f"{base}/api/workshop/scenario", json={"scenario": "flaky_retry"}).json()["run"]
        r5_done = wait_run_done(r5["run_id"], timeout_s=25.0)
        assert r5_done["succeeded_jobs"] == 4

        # Lab 6: WAF (blocked) + robots.txt (blocked) + SSRF 169.254.169.254 (failed/permanent)
        r6 = httpx.post(f"{base}/api/workshop/scenario", json={"scenario": "waf_and_robots"}).json()["run"]
        r6_done = wait_run_done(r6["run_id"], timeout_s=15.0)
        assert r6_done["blocked_jobs"] == 2
        assert r6_done["failed_jobs"] == 1

        # Lab 7A: TOR 3-Hop Onion Circuit -> 2 clean tor-check + 1 .onion intel succeed, 1 flagged exit blocked!
        r7a = httpx.post(f"{base}/api/workshop/scenario", json={"scenario": "tor_onion_lab"}).json()["run"]
        r7a_done = wait_run_done(r7a["run_id"], timeout_s=25.0)
        assert r7a_done["succeeded_jobs"] == 3
        assert r7a_done["blocked_jobs"] == 1

        # Lab 7B: Direct IP without TOR -> tor-check succeeds (exposes IP), .onion intel returns 403 blocked!
        r7b = httpx.post(f"{base}/api/workshop/scenario", json={"scenario": "tor_direct_blocked"}).json()["run"]
        r7b_done = wait_run_done(r7b["run_id"], timeout_s=20.0)
        assert r7b_done["succeeded_jobs"] == 1
        assert r7b_done["blocked_jobs"] == 1

        # Verify CSV & JSON export
        csv_resp = httpx.get(f"{base}/api/records/export.csv")
        assert csv_resp.status_code == 200 and "content_sha256" in csv_resp.text

        # Verify Worker Live Scaling & Pause/Resume
        sc_resp = httpx.post(f"{base}/api/workers/scale", json={"count": 5}).json()
        assert sc_resp["worker_count"] == 5
        assert httpx.post(f"{base}/api/workers/pause").json()["paused"] is True
        assert httpx.post(f"{base}/api/workers/resume").json()["paused"] is False
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
