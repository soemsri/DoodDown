# ✦ DoodDown Studio (มหาเวทย์ดูดดาว)

**Unified Web Extraction Prototype & Corporate Training Suite**  
ซอฟต์แวร์ต้นแบบสำหรับการดึงข้อมูลจากเว็บไซต์และชุดเอกสารการสอนสำหรับอบรมพนักงาน 20 ท่าน ซึ่งสำรวจและสังเคราะห์องค์ความรู้จริงมาจาก **8 โปรเจกต์ใน `D:\Gemini\Project`**:

- **Bestland** — Outbound-Polling Crawler Worker, Steel Browser Slot Isolation, Operator-Group Pacing + Jitter, Dynamic ProxyPool, Play/Pause/Stop/Drain, Honest Anti-Bot Detection
- **Billionaire** — Dynamic Proxy Discovery & Concurrent TLS Probe (`/cdn-cgi/trace`), `SafeHttpClient` (SSRF + Redirect Hop Verification + 10MB Cap + Gzip Bomb 50:1), `httpcore` SOCKS5 Timeout Guard, Bad-Payload Detection, Anti-Scraping Defense Perspective
- **NewsSweeper** — Durable Job Queue (`Lease Token` + `Fence Token` + `Idempotency Key`), Per-Domain Rate Limiter & Backpressure, Error Classification & Retry Policy, XXE-Safe RSS/Atom/Sitemap Parsers, Multi-Layer JSON-LD/OpenGraph/DOM Extractor, `BrowserSubrequestGuard`
- **ThailandData** — Multi-Queue Worker Isolation (`daily` / `backfill`), RFC 9309 `robots.txt` Compliance Engine, Rights-Gated Ingestion
- **Artex** — Egress Noise Profiles (`quiet` / `balanced` / `aggressive`), Token Bucket & Concurrency Governance
- **Insurance** — Stateful `AccountRunner` Worker, Idle Session Auto-Close & Safety Guard Rails
- **TradingAgents** — `curl_cffi` TLS Fingerprint Impersonation, Thai Buddhist Era (`พ.ศ. ↔ ค.ศ.`) Normalization & HTML Table Parsing
- **VirtualOffice** — SHA-256 & Semantic Content Fingerprinting for Deduplication

---

## วิธีเปิดใช้งาน (Quick Start)

### 1. รันซอฟต์แวร์ต้นแบบ DoodDown Studio
ดับเบิลคลิกไฟล์ `start_dooddown.bat` หรือรันใน Terminal:

```powershell
cd D:\Gemini\Project\DoodDown
python run_dooddown.py
```

จากนั้นเปิดเบราว์เซอร์ไปที่:
- **Control Center UI (แอพหลัก — สลับธีม `📸 Instagram` ↔ `✦ Cosmic เดิม` ได้ทันทีบนแถบด้านบน):** `http://127.0.0.1:5678/`
- **คู่มือประกอบการอบรม (Handbook + Interactive Quiz + สลับธีม + Print PDF):** `http://127.0.0.1:5678/docs-files/course_handbook.html` (มี PDF พร้อมแจกทั้ง 2 ธีม: `docs/course_handbook_instagram.pdf` และ `docs/course_handbook.pdf`)
- **สไลด์ประกอบการสอน 16:9 ฉบับรวมสมบูรณ์ (22 Slides · Professional Instagram Theme · Notes `N` + Grid `G` + PDF):** `http://127.0.0.1:5678/docs-files/training_slides.html` (ไฟล์ PDF พร้อมแจก: `docs/training_slides.pdf`)
- **ใบงานปฏิบัติการ 1 หน้าสำหรับแจก 20 คน:** `docs/workshop_cheatsheet.md`
- **OpenAPI / Swagger Docs:** `http://127.0.0.1:5678/docs`

### 2. รันชุดทดสอบอัตโนมัติ (Unit + Live E2E Tests)
```powershell
python -m pytest -v tests/test_dooddown.py
```

---

## โครงสร้างโปรเจกต์

```text
DoodDown/
├── run_dooddown.py              # Python entrypoint
├── start_dooddown.bat           # One-click Windows launcher
├── pyproject.toml
├── requirements.txt
├── dooddown/                    # Unified Extraction Engine
│   ├── config.py                # Noise Profiles (Artex) & 8-Project Lineage
│   ├── database.py              # Thread-safe SQLite WAL persistence
│   ├── security.py              # SafeHttpClient (SSRF, Gzip Bomb, SOCKS5 Guard) & BrowserSubrequestGuard
│   ├── robots_gate.py           # RFC 9309 robots.txt evaluator
│   ├── proxy_pool.py            # Dynamic Proxy Pool (Discovery, TLS Verify, Atomic LRU, Quarantine)
│   ├── rate_limiter.py          # Per-Domain Rate Limiter, Pacing + Jitter, Backpressure
│   ├── retry_policy.py          # HTTP/Exception Taxonomy & Jittered Exponential Backoff
│   ├── extractors.py            # XXE-Safe RSS/Atom/Sitemap, JSON-LD, DOM, Tables, พ.ศ.→ค.ศ., SHA-256
│   ├── job_queue.py             # Durable Job Queue + Lease/Fence Tokens + Idempotency
│   ├── worker.py                # Autonomous 1–8 Slot Crawler Worker Pool
│   ├── sandbox_site.py          # Built-in Classroom Sandbox Lab (/sandbox/*)
│   └── server.py                # FastAPI Control Plane + SSE Telemetry + Export CSV/JSON
├── web/                         # Dark-Cosmic Mission Control Web UI
│   ├── index.html
│   ├── styles.css
│   └── app.js
├── docs/                        # Professional Training Courseware (20 Employees)
│   ├── assets/                  # 4 Custom High-Res 3D Editorial Illustrations
│   ├── course_handbook.html     # Full Handbook (Interactive Quiz + A4 Print-to-PDF)
│   ├── training_slides.html     # 16-Slide 16:9 Keynote Deck (Instagram + Cosmic, Notes, Grid, PDF)
│   └── workshop_cheatsheet.md   # Printable 1-Page Trainee Lab Sheet
└── tests/
    └── test_dooddown.py         # 9 Comprehensive Unit + Live E2E Tests
```
