"""Unified Dynamic Proxy Pool Engine.

Consolidated from:
- Billionaire `proxy_service.py`: Public list discovery (ProxyScrape, GeoNode, GitHub), concurrent TLS
  verification against Cloudflare `/cdn-cgi/trace`, exit IP + country + latency scoring, auto-prune.
- Bestland `proxy-service.ts`: Dual mode (auto_public / custom), secret masking, round-robin failover.
- NewsSweeper `connectors/proxy.py`: Trusted vs. untrusted isolation, quarantine/cooldown with graceful fallback.
- Classroom Sandbox Virtual Exit Nodes: Safe simulated exit nodes (`sandbox://exit-th-01:8080`, etc.) so 20
  trainees can demonstrate real IP rotation vs. 429 rate-limiting live in a classroom without paid proxies!
"""

from __future__ import annotations

import ipaddress
import random
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from dooddown.database import Database, utc_now_iso
from dooddown.security import install_httpcore_socks_timeout_guard

install_httpcore_socks_timeout_guard()

DEFAULT_PUBLIC_SOURCES = [
    "https://api.proxyscrape.com/v2/?request=displayproxies&protocol=http&timeout=5000&country=TH&ssl=all&anonymity=all",
    "https://api.proxyscrape.com/v2/?request=displayproxies&protocol=http&timeout=5000&country=all&ssl=all&anonymity=all",
    "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt",
    "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt",
    "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/socks5.txt",
]

CLOUDFLARE_TRACE_URL = "https://www.cloudflare.com/cdn-cgi/trace"

# Classroom virtual exit nodes for safe live demonstration on /sandbox/*
SANDBOX_VIRTUAL_PROXIES = [
    ("sandbox://th-bkk-01.dooddown.lab:8080", "203.150.11.101", "TH", 28.0),
    ("sandbox://th-cnx-02.dooddown.lab:8080", "203.150.22.102", "TH", 34.0),
    ("sandbox://sg-sin-03.dooddown.lab:8080", "103.28.33.103", "SG", 49.0),
    ("sandbox://jp-tyo-04.dooddown.lab:8080", "45.76.44.104", "JP", 86.0),
    ("sandbox://th-hkt-05.dooddown.lab:8080", "203.150.55.105", "TH", 41.0),
    ("sandbox://us-sjc-06.dooddown.lab:8080", "198.51.66.106", "US", 152.0),
]


@dataclass(frozen=True)
class ParsedProxy:
    url: str
    protocol: str
    host: str
    port: int


@dataclass(frozen=True)
class ProxyVerificationResult:
    is_valid: bool
    latency_ms: float
    exit_ip: str | None = None
    country: str | None = None
    status_code: int | None = None
    error: str | None = None


def mask_proxy_url(url: str) -> str:
    """Mask embedded username:password credentials before displaying in UI or logs."""
    try:
        parts = urlsplit(url)
        if parts.username or parts.password:
            host_port = f"{parts.hostname}:{parts.port}" if parts.port else (parts.hostname or "")
            return f"{parts.scheme}://***:***@{host_port}"
    except Exception:
        pass
    return url


def parse_proxy_candidate(
    raw: str,
    *,
    default_protocol: str = "http",
    require_public_ip: bool = False,
) -> ParsedProxy | None:
    """Normalize proxy line (`http://user:pass@host:port`, `socks5://ip:port`, or `ip:port`)."""
    line = raw.strip()
    if not line or line.startswith("#") or line.startswith("{"):
        return None

    protocol = default_protocol
    auth_part = ""
    host_port = line

    if "://" in line:
        scheme, rest = line.split("://", 1)
        protocol = scheme.lower()
        if protocol == "socks5":
            protocol = "socks5h"  # Remote DNS resolution prevents DNS leaks (NewsSweeper lesson!)
        if protocol not in ("http", "https", "socks5h", "sandbox"):
            return None
        host_port = rest

    if "@" in host_port:
        auth_part, host_port = host_port.rsplit("@", 1)
        auth_part += "@"

    if ":" not in host_port:
        return None

    host, port_str = host_port.rsplit(":", 1)
    host = host.strip().strip("[]")
    port_str = port_str.strip()
    if not host:
        return None

    try:
        port = int(port_str)
        if not (1 <= port <= 65535):
            return None
    except ValueError:
        return None

    if require_public_ip and protocol != "sandbox":
        try:
            ip_obj = ipaddress.ip_address(host)
            if not ip_obj.is_global:
                return None
        except ValueError:
            return None

    normalized = f"{protocol}://{auth_part}{host}:{port}"
    clean_proto = "socks5" if protocol.startswith("socks5") else protocol
    return ParsedProxy(url=normalized, protocol=clean_proto, host=host, port=port)


def verify_proxy(
    proxy_url: str,
    *,
    timeout: float = 4.0,
    test_target: str = CLOUDFLARE_TRACE_URL,
) -> ProxyVerificationResult:
    """Verify proxy over real TLS endpoint (Cloudflare trace) to confirm exit IP, country, and latency."""
    if proxy_url.startswith("sandbox://"):
        for url, exit_ip, country, base_lat in SANDBOX_VIRTUAL_PROXIES:
            if url == proxy_url:
                return ProxyVerificationResult(
                    is_valid=True,
                    latency_ms=round(base_lat + random.uniform(-4.0, 8.0), 1),
                    exit_ip=exit_ip,
                    country=country,
                    status_code=200,
                )
        return ProxyVerificationResult(
            is_valid=True,
            latency_ms=round(random.uniform(25.0, 95.0), 1),
            exit_ip=f"203.150.{random.randint(10,250)}.{random.randint(2,250)}",
            country="TH",
            status_code=200,
        )

    t0 = time.perf_counter()
    timeout_cfg = httpx.Timeout(connect=min(timeout, 2.5), read=timeout, write=timeout, pool=timeout)
    try:
        with httpx.Client(
            proxy=proxy_url,
            timeout=timeout_cfg,
            follow_redirects=True,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0 Safari/537.36",
            },
        ) as client:
            resp = client.get(test_target)
            latency_ms = round((time.perf_counter() - t0) * 1000, 1)
            if resp.status_code not in (200, 204):
                return ProxyVerificationResult(
                    is_valid=False,
                    latency_ms=latency_ms,
                    status_code=resp.status_code,
                    error=f"HTTP {resp.status_code}",
                )
            exit_ip: str | None = None
            country: str | None = None
            if "cdn-cgi/trace" in test_target:
                fields = dict(
                    line.split("=", 1) for line in resp.text.splitlines() if "=" in line
                )
                raw_ip = fields.get("ip")
                country = fields.get("loc")
                if not raw_ip:
                    return ProxyVerificationResult(
                        is_valid=False,
                        latency_ms=latency_ms,
                        status_code=resp.status_code,
                        error="Missing exit IP in Cloudflare trace",
                    )
                ip_obj = ipaddress.ip_address(raw_ip.strip())
                if not ip_obj.is_global:
                    return ProxyVerificationResult(
                        is_valid=False,
                        latency_ms=latency_ms,
                        status_code=resp.status_code,
                        error=f"Non-public exit IP {raw_ip}",
                    )
                exit_ip = str(ip_obj)
            return ProxyVerificationResult(
                is_valid=True,
                latency_ms=latency_ms,
                exit_ip=exit_ip,
                country=country,
                status_code=resp.status_code,
            )
    except Exception as exc:
        return ProxyVerificationResult(
            is_valid=False,
            latency_ms=round((time.perf_counter() - t0) * 1000, 1),
            error=f"{type(exc).__name__}: {exc}",
        )


def is_bad_proxy_payload(content: bytes, *, expects_json: bool = False) -> bool:
    """Detect transparent proxy hijacking / captive portals (from Billionaire `http_client.py`)."""
    if not expects_json:
        return False
    stripped = content.lstrip()
    if not stripped:
        return True
    prefix = stripped[:20].lower()
    return prefix.startswith((b"<!doctype", b"<html", b"<head", b"<body", b"<"))


def fetch_public_candidates(
    sources: list[str] | None = None,
    *,
    timeout: float = 5.0,
    limit_per_source: int = 80,
) -> list[str]:
    """Download candidate proxy strings from public open-source lists."""
    src_list = sources or DEFAULT_PUBLIC_SOURCES
    candidates: list[str] = []
    seen: set[str] = set()

    with httpx.Client(timeout=timeout) as client:
        for src in src_list:
            try:
                resp = client.get(src)
                if resp.status_code != 200:
                    continue
                default_proto = "socks5h" if "socks" in src.lower() else "http"
                lines = [
                    ln.strip()
                    for ln in resp.text.splitlines()
                    if ln.strip() and not ln.startswith("#")
                ]
                if len(lines) > limit_per_source:
                    step = max(1, len(lines) // limit_per_source)
                    lines = lines[::step][:limit_per_source]
                for ln in lines:
                    parsed = parse_proxy_candidate(
                        ln, default_protocol=default_proto, require_public_ip=True
                    )
                    if parsed and parsed.url not in seen:
                        seen.add(parsed.url)
                        candidates.append(parsed.url)
            except Exception:
                continue

    random.shuffle(candidates)
    return candidates


class ProxyPoolManager:
    """Database-backed Dynamic Proxy Pool with round-robin rotation, quarantine, and verification."""

    def __init__(self, db: Database, *, max_fails: int = 3, cooldown_seconds: int = 120) -> None:
        self.db = db
        self.max_fails = max_fails
        self.cooldown_seconds = cooldown_seconds
        self._rr_index = 0
        self._lock = threading.Lock()

    def seed_sandbox_proxies(self) -> list[dict[str, Any]]:
        """Seed 6 simulated exit nodes for safe live classroom demonstration."""
        now = utc_now_iso()
        with self.db.transaction() as conn:
            for url, exit_ip, country, lat in SANDBOX_VIRTUAL_PROXIES:
                parsed = parse_proxy_candidate(url)
                if not parsed:
                    continue
                conn.execute(
                    """
                    INSERT INTO proxies (
                        proxy_id, url, protocol, host, port, source_type, is_trusted,
                        status, latency_ms, exit_ip, country, success_count, fail_count,
                        last_checked_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 'sandbox', 1, 'active', ?, ?, ?, 1, 0, ?, ?, ?)
                    ON CONFLICT(url) DO UPDATE SET
                        status='active', latency_ms=excluded.latency_ms,
                        exit_ip=excluded.exit_ip, country=excluded.country,
                        fail_count=0, cooldown_until=NULL, updated_at=excluded.updated_at
                    """,
                    (
                        str(uuid4()),
                        parsed.url,
                        parsed.protocol,
                        parsed.host,
                        parsed.port,
                        lat,
                        exit_ip,
                        country,
                        now,
                        now,
                        now,
                    ),
                )
        self.db.emit_event(
            "สร้าง Classroom Virtual Proxy Pool 6 โหนด (TH/SG/JP/US) สำหรับทดลองหมุน IP สำเร็จ",
            category="proxy",
            level="success",
        )
        return self.list_proxies()

    def add_custom_proxies(
        self,
        raw_lines: list[str],
        *,
        verify: bool = True,
        is_trusted: bool = True,
        verifier: Callable[[str], ProxyVerificationResult] | None = None,
    ) -> dict[str, Any]:
        """Import and optionally verify custom / residential / ISP proxies."""
        test_fn = verifier or verify_proxy
        added = 0
        invalid = 0
        results: list[dict[str, Any]] = []
        now = utc_now_iso()

        for line in raw_lines:
            parsed = parse_proxy_candidate(line, default_protocol="http", require_public_ip=False)
            if not parsed:
                invalid += 1
                continue

            if verify:
                vres = test_fn(parsed.url)
                status = "active" if vres.is_valid else "dead"
                latency_ms = vres.latency_ms
                exit_ip = vres.exit_ip
                country = vres.country
                fail_count = 0 if vres.is_valid else 1
            else:
                status = "active"
                latency_ms = 500.0
                exit_ip = None
                country = None
                fail_count = 0

            with self.db.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO proxies (
                        proxy_id, url, protocol, host, port, source_type, is_trusted,
                        status, latency_ms, exit_ip, country, success_count, fail_count,
                        last_checked_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(url) DO UPDATE SET
                        status=excluded.status, latency_ms=excluded.latency_ms,
                        exit_ip=COALESCE(excluded.exit_ip, proxies.exit_ip),
                        country=COALESCE(excluded.country, proxies.country),
                        fail_count=excluded.fail_count, cooldown_until=NULL,
                        last_checked_at=excluded.last_checked_at, updated_at=excluded.updated_at
                    """,
                    (
                        str(uuid4()),
                        parsed.url,
                        parsed.protocol,
                        parsed.host,
                        parsed.port,
                        "sandbox" if parsed.protocol == "sandbox" else "custom",
                        1 if is_trusted else 0,
                        status,
                        latency_ms,
                        exit_ip,
                        country,
                        1 if status == "active" else 0,
                        fail_count,
                        now,
                        now,
                        now,
                    ),
                )
            added += 1
            results.append(
                {
                    "url": mask_proxy_url(parsed.url),
                    "status": status,
                    "latency_ms": latency_ms,
                    "exit_ip": exit_ip,
                    "country": country,
                }
            )

        self.db.emit_event(
            f"นำเข้า Custom Proxy จำนวน {added} รายการ (ไม่ถูกต้อง {invalid})",
            category="proxy",
        )
        return {"added": added, "invalid": invalid, "results": results}

    def discover_public_proxies(
        self,
        *,
        needed_count: int = 8,
        max_batch: int = 35,
        timeout: float = 3.5,
        candidate_fetcher: Callable[[], list[str]] | None = None,
        verifier: Callable[[str], ProxyVerificationResult] | None = None,
    ) -> dict[str, Any]:
        """Auto-discover & concurrently verify open-source public proxies (Billionaire/Bestland pattern)."""
        fetcher = candidate_fetcher or fetch_public_candidates
        test_fn = verifier or (lambda u: verify_proxy(u, timeout=timeout))

        candidates = fetcher()[:max_batch]
        if not candidates:
            return {"tested": 0, "verified": 0, "proxies": []}

        verified_rows: list[tuple[ParsedProxy, ProxyVerificationResult]] = []
        with ThreadPoolExecutor(max_workers=min(20, len(candidates))) as pool:
            futs = {pool.submit(test_fn, url): url for url in candidates}
            try:
                for fut in as_completed(futs, timeout=(timeout * 2.5) + 2):
                    url = futs[fut]
                    try:
                        res = fut.result()
                        if res.is_valid:
                            parsed = parse_proxy_candidate(url)
                            if parsed:
                                verified_rows.append((parsed, res))
                                if len(verified_rows) >= needed_count * 2:
                                    break
                    except Exception:
                        continue
            except FuturesTimeoutError:
                pass

        verified_rows.sort(key=lambda item: item[1].latency_ms)
        chosen = verified_rows[:needed_count]
        now = utc_now_iso()

        with self.db.transaction() as conn:
            for parsed, res in chosen:
                conn.execute(
                    """
                    INSERT INTO proxies (
                        proxy_id, url, protocol, host, port, source_type, is_trusted,
                        status, latency_ms, exit_ip, country, success_count, fail_count,
                        last_checked_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 'public', 0, 'active', ?, ?, ?, 1, 0, ?, ?, ?)
                    ON CONFLICT(url) DO UPDATE SET
                        status='active', latency_ms=excluded.latency_ms,
                        exit_ip=excluded.exit_ip, country=excluded.country,
                        fail_count=0, cooldown_until=NULL, last_checked_at=excluded.last_checked_at,
                        updated_at=excluded.updated_at
                    """,
                    (
                        str(uuid4()),
                        parsed.url,
                        parsed.protocol,
                        parsed.host,
                        parsed.port,
                        res.latency_ms,
                        res.exit_ip,
                        res.country,
                        now,
                        now,
                        now,
                    ),
                )

        self.db.emit_event(
            f"Auto-Discovery สแกน Public Proxy {len(candidates)} รายการ → ผ่านเกณฑ์ TLS {len(chosen)} โหนด",
            category="proxy",
            level="success" if chosen else "warn",
        )
        return {
            "tested": len(candidates),
            "verified": len(chosen),
            "proxies": [
                {
                    "url": mask_proxy_url(p.url),
                    "protocol": p.protocol,
                    "latency_ms": r.latency_ms,
                    "exit_ip": r.exit_ip,
                    "country": r.country,
                }
                for p, r in chosen
            ],
        }

    def get_next_proxy(
        self,
        *,
        for_sandbox: bool = False,
        exclude_urls: set[str] | None = None,
        require_trusted: bool = False,
    ) -> dict[str, Any] | None:
        """Select the next healthy proxy via latency-ordered round-robin, skipping quarantined nodes."""
        now_iso = utc_now_iso()
        excluded = exclude_urls or set()

        with self._lock:
            with self.db.transaction() as conn:
                if for_sandbox:
                    rows = conn.execute(
                        """
                        SELECT * FROM proxies
                        WHERE source_type = 'sandbox' AND status != 'dead'
                          AND (cooldown_until IS NULL OR cooldown_until <= ?)
                        ORDER BY COALESCE(last_used_at, '') ASC, latency_ms ASC, created_at ASC
                        """,
                        (now_iso,),
                    ).fetchall()
                else:
                    query = """
                        SELECT * FROM proxies
                        WHERE source_type != 'sandbox' AND status != 'dead'
                          AND (cooldown_until IS NULL OR cooldown_until <= ?)
                    """
                    params: list[Any] = [now_iso]
                    if require_trusted:
                        query += " AND is_trusted = 1"
                    query += " ORDER BY COALESCE(last_used_at, '') ASC, latency_ms ASC, created_at ASC"
                    rows = conn.execute(query, params).fetchall()

                candidates = [dict(r) for r in rows if r["url"] not in excluded]
                if not candidates:
                    return None

                chosen = candidates[0]
                self._rr_index += 1
                # Monotonic microsecond-distinct timestamp so LRU ordering never collides on fast threads
                now_pick = f"{utc_now_iso()}#{self._rr_index:08d}"
                conn.execute(
                    "UPDATE proxies SET last_used_at = ?, updated_at = ? WHERE proxy_id = ?",
                    (now_pick, now_iso, chosen["proxy_id"]),
                )
        return chosen

    def record_success(self, proxy_url: str, latency_ms: float | None = None) -> None:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT proxy_id, latency_ms, success_count FROM proxies WHERE url = ?",
                (proxy_url,),
            ).fetchone()
            if not row:
                return
            new_lat = (
                round((float(row["latency_ms"]) + latency_ms) / 2.0, 1)
                if latency_ms is not None
                else row["latency_ms"]
            )
            conn.execute(
                """
                UPDATE proxies
                SET status='active', fail_count=0, cooldown_until=NULL,
                    success_count=success_count+1, latency_ms=?, updated_at=?
                WHERE proxy_id=?
                """,
                (new_lat, now, row["proxy_id"]),
            )

    def record_failure(self, proxy_url: str, *, reason: str = "") -> str:
        """Increment failure count; quarantine on first failures, mark dead after `max_fails`."""
        now = datetime.now(UTC)
        now_iso = now.isoformat()
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT proxy_id, fail_count FROM proxies WHERE url = ?",
                (proxy_url,),
            ).fetchone()
            if not row:
                return "missing"
            fails = int(row["fail_count"]) + 1
            if fails >= self.max_fails:
                new_status = "dead"
                cooldown_until = None
            else:
                new_status = "quarantined"
                cooldown_until = (now + timedelta(seconds=self.cooldown_seconds)).isoformat()
            conn.execute(
                """
                UPDATE proxies
                SET status=?, fail_count=?, cooldown_until=?, updated_at=?
                WHERE proxy_id=?
                """,
                (new_status, fails, cooldown_until, now_iso, row["proxy_id"]),
            )
        self.db.emit_event(
            f"Proxy {mask_proxy_url(proxy_url)} → {new_status} (fail={fails}/{self.max_fails}) {reason}",
            category="proxy",
            level="warn",
        )
        return new_status

    def delete_proxy(self, proxy_id: str) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM proxies WHERE proxy_id = ?", (proxy_id,))
            return cur.rowcount > 0

    def health_check_all(self) -> dict[str, Any]:
        """Re-verify every stored proxy and prune dead ones."""
        with self.db.read() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM proxies").fetchall()]
        healthy = 0
        failed = 0
        now = utc_now_iso()
        for row in rows:
            res = verify_proxy(row["url"], timeout=3.5)
            with self.db.transaction() as conn:
                if res.is_valid:
                    healthy += 1
                    conn.execute(
                        """
                        UPDATE proxies
                        SET status='active', latency_ms=?, exit_ip=COALESCE(?, exit_ip),
                            country=COALESCE(?, country), fail_count=0, cooldown_until=NULL,
                            last_checked_at=?, updated_at=?
                        WHERE proxy_id=?
                        """,
                        (res.latency_ms, res.exit_ip, res.country, now, now, row["proxy_id"]),
                    )
                else:
                    failed += 1
                    conn.execute(
                        """
                        UPDATE proxies
                        SET status='dead', fail_count=fail_count+1, last_checked_at=?, updated_at=?
                        WHERE proxy_id=?
                        """,
                        (now, now, row["proxy_id"]),
                    )
        self.db.emit_event(
            f"Health-Check Proxy ทั้งหมด {len(rows)} โหนด → พร้อมใช้ {healthy} / ไม่ตอบสนอง {failed}",
            category="proxy",
        )
        return {"checked": len(rows), "healthy": healthy, "failed": failed}

    def list_proxies(self) -> list[dict[str, Any]]:
        now_iso = utc_now_iso()
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT * FROM proxies ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'quarantined' THEN 1 ELSE 2 END, latency_ms ASC"
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if d["status"] == "quarantined" and d["cooldown_until"] and d["cooldown_until"] <= now_iso:
                d["status"] = "active"
            d["display_url"] = mask_proxy_url(d["url"])
            d["is_trusted"] = bool(d["is_trusted"])
            out.append(d)
        return out

    def stats(self) -> dict[str, Any]:
        items = self.list_proxies()
        active = [p for p in items if p["status"] == "active"]
        quarantined = [p for p in items if p["status"] == "quarantined"]
        dead = [p for p in items if p["status"] == "dead"]
        sandbox = [p for p in active if p["source_type"] == "sandbox"]
        real = [p for p in active if p["source_type"] != "sandbox"]
        avg_lat = (
            round(sum(p["latency_ms"] for p in active) / len(active), 1) if active else None
        )
        return {
            "total": len(items),
            "active": len(active),
            "active_real": len(real),
            "active_sandbox": len(sandbox),
            "quarantined": len(quarantined),
            "dead": len(dead),
            "avg_latency_ms": avg_lat,
        }
