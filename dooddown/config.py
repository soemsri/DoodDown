"""Configuration, Egress Noise Profiles (from Artex), and Project Knowledge Lineage."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
WEB_DIR = PROJECT_ROOT / "web"
DOCS_DIR = PROJECT_ROOT / "docs"
DEFAULT_DB_PATH = DATA_DIR / "dooddown.db"


@dataclass(frozen=True)
class NoiseProfile:
    """Egress pacing profile inspired by Artex (`egress/egress.go`) and Bestland."""

    name: str
    label_th: str
    rps_per_host: float
    burst: int
    max_per_host: int
    max_global: int
    min_delay_ms: int
    jitter_ms: int
    hourly_budget: int
    max_retries: int
    base_backoff_s: float
    description_th: str


NOISE_PROFILES: dict[str, NoiseProfile] = {
    "quiet": NoiseProfile(
        name="quiet",
        label_th="สุขุมนุ่มลึก (Quiet)",
        rps_per_host=0.5,
        burst=2,
        max_per_host=1,
        max_global=4,
        min_delay_ms=1200,
        jitter_ms=800,
        hourly_budget=180,
        max_retries=3,
        base_backoff_s=2.0,
        description_th="ดึงทีละ 1 หน้าต่อโดเมน เว้นจังหวะพร้อมสุ่ม Jitter เหมาะกับเว็บที่เข้มงวดและ Production ระยะยาว",
    ),
    "balanced": NoiseProfile(
        name="balanced",
        label_th="สมดุล (Balanced)",
        rps_per_host=2.0,
        burst=4,
        max_per_host=2,
        max_global=8,
        min_delay_ms=450,
        jitter_ms=350,
        hourly_budget=600,
        max_retries=3,
        base_backoff_s=1.0,
        description_th="สมดุลระหว่างความเร็วและความสุภาพ เหมาะกับงานดึงข้อมูลประจำวันและการสอนในห้องเรียน",
    ),
    "aggressive": NoiseProfile(
        name="aggressive",
        label_th="พายุหมุน (Aggressive)",
        rps_per_host=8.0,
        burst=12,
        max_per_host=4,
        max_global=16,
        min_delay_ms=100,
        jitter_ms=100,
        hourly_budget=2400,
        max_retries=2,
        base_backoff_s=0.5,
        description_th="ยิงความเร็วสูง ใช้เฉพาะเว็บ Sandbox ทดสอบ Rate Limit หรือ API ที่ได้รับอนุญาตอย่างเป็นทางการ",
    ),
}


@dataclass
class AppSettings:
    host: str = os.getenv("DOODDOWN_HOST", "127.0.0.1")
    port: int = int(os.getenv("DOODDOWN_PORT", "5678"))
    db_path: Path = Path(os.getenv("DOODDOWN_DB_PATH", str(DEFAULT_DB_PATH)))
    user_agent: str = os.getenv(
        "DOODDOWN_USER_AGENT",
        "DoodDownBot/1.0 (+https://dooddown.internal/training; respectful-crawler)",
    )
    browser_user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    default_workers: int = int(os.getenv("DOODDOWN_WORKERS", "3"))
    max_workers: int = 8
    lease_duration_seconds: int = 30
    robots_policy: str = os.getenv("DOODDOWN_ROBOTS_POLICY", "enforce")  # enforce | advisory | ignore
    default_noise_profile: str = os.getenv("DOODDOWN_NOISE_PROFILE", "balanced")

    @property
    def sandbox_origin(self) -> str:
        return f"http://{self.host}:{self.port}"


PROJECT_LINEAGE: list[dict[str, Any]] = [
    {
        "project": "Bestland",
        "domain": "อสังหาริมทรัพย์ไทย (10 เว็บประกาศ)",
        "key_modules": [
            "scripts/run-crawler-worker.mjs",
            "app/core/proxy-service.ts",
            "app/core/crawler-control.ts",
            "ingestion/steel-browser.ts",
            "ingestion/thai-portals-parsers.ts",
        ],
        "patterns_harvested": [
            "Outbound-Polling Crawler Worker (ไม่ต้องเปิด Port ขาเข้า)",
            "Operator-Group Serialization Gate + Random Jitter",
            "Play / Pause / Stop / Drain + Live Worker Scaling (1–8 Slots)",
            "Honest Anti-Bot Detection (401/403/CAPTCHA → blocked, 429 → cooldown)",
            "SPA Hydration Retry & Dynamic ProxyPool",
        ],
    },
    {
        "project": "Billionaire",
        "domain": "ข้อมูลบริษัทและตลาดทุนไทย (DBD, SEC, SET, Creden)",
        "key_modules": [
            "packages/core/billionaire_core/proxy_service.py",
            "packages/core/billionaire_core/http_client.py",
            "packages/core/billionaire_core/sec_scraper.py",
            "docs/anti-scraping.md",
        ],
        "patterns_harvested": [
            "Dynamic Proxy Discovery & Concurrent TLS Probe (/cdn-cgi/trace)",
            "SafeHttpClient: SSRF Guard, Redirect Verification, 10MB Cap, Gzip Bomb 50:1",
            "httpcore SOCKS5 Timeout Guard (กันค้างถาวรเมื่อ Proxy เงียบ)",
            "Bad-Payload Detection (จับ Captive Portal HTML เมื่อขอ JSON)",
            "Anti-Scraping Defense Perspective (Redis Lua Quota, Nginx, WAF)",
        ],
    },
    {
        "project": "NewsSweeper",
        "domain": "รวบรวมข่าวและโซเชียลหลายช่องทาง (Web, RSS, Sitemap, Social)",
        "key_modules": [
            "workers/http_worker.py",
            "packages/core/newssweeper_core/job_service.py",
            "packages/core/newssweeper_core/rate_limiter.py",
            "packages/core/newssweeper_core/retry_policy.py",
            "packages/core/newssweeper_core/article_extractor.py",
            "packages/core/newssweeper_core/website_discovery.py",
            "packages/core/newssweeper_core/browser_fetcher.py",
        ],
        "patterns_harvested": [
            "Durable Job Queue State Machine + Lease/Fence Token + Idempotency Key",
            "Error Taxonomy (transient, rate_limit, auth_failure, not_found, permanent)",
            "Per-Domain Budget & Exponential Backpressure Controller",
            "XXE-Safe RSS 2.0 / Atom 1.0 / XML Sitemap Parsers",
            "Multi-Layer Extractor (JSON-LD + Open Graph + Semantic DOM)",
            "Browser Subrequest Guard (บล็อกภาพ/ฟอนต์/SSRF ระหว่างเรนเดอร์)",
        ],
    },
    {
        "project": "ThailandData",
        "domain": "Global Watch Data Engine (Rights-Gated Ingestion)",
        "key_modules": [
            "workers/worker.py",
            "packages/core/watchdata_core/robots.py",
            "packages/core/watchdata_core/rights.py",
            "packages/core/watchdata_core/fetcher.py",
        ],
        "patterns_harvested": [
            "Multi-Queue Worker Isolation (แยกคิว daily ออกจาก backfill)",
            "RFC 9309 robots.txt Strict Evaluator (Longest-match, Wildcard, Allow tie-break)",
            "Rights-Gated Ingestion (ตรวจสิทธิ์และใบอนุญาตก่อนดึงทุกครั้ง)",
        ],
    },
    {
        "project": "Artex",
        "domain": "Egress Traffic Governor & API Recon",
        "key_modules": [
            "egress/egress.go",
            "skills/api-recon/scripts/",
        ],
        "patterns_harvested": [
            "Configurable Noise Profiles (quiet / balanced / aggressive)",
            "Token Bucket + Per-Host/Global Concurrency Cap + Request Coalescing",
        ],
    },
    {
        "project": "Insurance",
        "domain": "ระบบ Automation พอร์ทัล พ.ร.บ. (Playwright)",
        "key_modules": [
            "bot/src/worker/index.ts",
            "bot/src/rvp/session.ts",
            "bot/src/rvp/guard.ts",
        ],
        "patterns_harvested": [
            "Stateful AccountRunner Worker & Idle Session Auto-Close",
            "Safety Guard Rails & Stale Job Recovery",
        ],
    },
    {
        "project": "TradingAgents",
        "domain": "Financial Dataflows (SEC Thailand, EDGAR, Yahoo, News)",
        "key_modules": [
            "tradingagents/dataflows/vendors/sec_thailand.py",
            "tradingagents/dataflows/vendors/google_news.py",
        ],
        "patterns_harvested": [
            "TLS Fingerprint Impersonation (curl_cffi) เมื่อเว็บ Reset Plain HTTP",
            "HTML Table Parser & Thai Buddhist Era (พ.ศ. ↔ ค.ศ.) Normalization",
        ],
    },
    {
        "project": "VirtualOffice",
        "domain": "Autonomous Market Scout Agents",
        "key_modules": [
            "backend/adapters/agents/scout_hash.py",
            "backend/adapters/agents/scout_agent.py",
        ],
        "patterns_harvested": [
            "Content & Semantic Fingerprinting (SHA-256) สำหรับ Deduplication",
        ],
    },
]
