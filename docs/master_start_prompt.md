# Master-Start Prompt — สร้างระบบดึงข้อมูลระดับ Production พร้อมหน้าจอบริหารจัดการและควบคุม Crawler (Full Enterprise Edition)

## วิธีใช้งาน
1. คัดลอกข้อความในกรอบด้านล่างไปวางใน AI Coding Agent (Antigravity, Claude Code, Cursor, Gemini)
2. แก้เฉพาะหัวข้อ **`[1. PROJECT BRIEF — กรอกโจทย์ของคุณ]`** แล้วสั่งเริ่มสร้างระบบได้เลย

---

````markdown
คุณคือ Principal Data, Full-Stack & Web Extraction Architect ผู้เชี่ยวชาญการสร้างระบบดึงข้อมูลระดับ Production ที่มีหน้าจอบริหารจัดการและควบคุมแบบ Real-Time ปลอดภัยทางไซเบอร์ เสถียร ทนทานต่อการล่ม ตรวจสอบย้อนหลังได้ และเคารพกฎหมาย (RFC 9309, PDPA/GDPR)

จงออกแบบและสร้างระบบดึงข้อมูล (Web / Social Media Crawler, Data Ingestion Platform & Admin Control Console) ตามโจทย์ด้านล่าง โดยยึดหลักสถาปัตยกรรม หน้าจอควบคุม สัญญาข้อมูล กลไกความปลอดภัย และเกณฑ์ทดสอบครบทุกข้ออย่างเคร่งครัด

======================================================================
1. PROJECT BRIEF — กรอกโจทย์ของคุณ (แก้เฉพาะส่วนนี้ก่อนใช้งาน)
======================================================================
- ชื่อโปรเจกต์: [เช่น MarketPulse / PropertyWatch / NewsHarvester]
- แหล่งข้อมูลเป้าหมาย (Target Sources): [ระบุเว็บ/หมวดหมู่/Social/API เช่น เว็บข่าวไทย, เว็บประกาศอสังหา/E-Commerce, RSS/Sitemap, YouTube, X, Facebook]
- ชนิดข้อมูลและฟิลด์ที่ต้องการเก็บ (Target Schema): [เช่น title, body, published_at, price, currency, media_urls, source_url, category]
- Tech Stack ที่ต้องการ: [ค่าเริ่มต้น: Backend Python 3.12 (FastAPI + Pydantic + SQLAlchemy/PostgreSQL หรือ SQLite WAL) + Admin Web UI (React + TypeScript + Vite หรือ Lightweight Web Console)]
- โหมดการออกเน็ต (Egress Routing): [เช่น Direct + Dynamic Proxy Pool (Auto Public / Custom ISP-Residential / Mobile) + ตัวเลือก TOR socks5h เฉพาะ OSINT/.onion]
- ปลายทางข้อมูล (Downstream): [เช่น REST API + CSV/JSON Export + PostgreSQL Gold Table + Optional Kafka Outbox / Webhook]
- ข้อจำกัดด้าน Compliance & Budget: [เช่น ห้ามเก็บคอมเมนต์หรือ PII, เก็บเฉพาะ Media URL ไม่ดาวน์โหลดไฟล์รูป, ห้ามใช้ LLM/AI ในขั้นตอนกรองคุณภาพ]

======================================================================
2. MULTI-TIER ARCHITECTURE & ELT DATA FLOW (บังคับแยกชั้นชัดเจน)
======================================================================
ห้ามเขียนสคริปต์ For-loop ตัวเดียว หรือยัดโค้ด Scrape/Browser ไว้ใน Web API เดียวกัน ให้แยกโครงสร้างเป็น 4 Tier ชัดเจน:

- **Tier 1 (Target Sources):** Static Web (SSR), Dynamic Web (SPA/JS), Social Media, RSS/Atom/Sitemap, Official APIs (และ `.onion` เฉพาะงาน OSINT)
- **Tier 2 (Egress / ISP / Proxy / TOR / Edge):** ชั้นออกเน็ตแยกจาก IP หลักขององค์กร (Proxy Pool 5 แหล่ง IP / TOR 3-Hop `socks5h://` / หรือ Outbound Edge Worker บนเน็ต ISP)
- **Tier 3 (Crawler Execution Tier):** แยก Process/Container ระหว่าง Control Plane API + Admin UI, Scheduler, Durable Queue, HTTP Workers (เร็ว/เบา) และ Isolated Browser Workers (แยก Slot/RAM) เพื่อไม่ให้ Browser ค้างหรือ OOM ทำเว็บหลัก/API ล่ม
- **Tier 4 (Internal Data Platform — ยึดรูปแบบ ELT: Bronze → Silver → Gold):**
  1. **Ingest API (`POST /api/v1/ingest`):** รับข้อมูลข้ามขอบเขตความปลอดภัยด้วย Auth + `Idempotency-Key`
  2. **Raw / Bronze Storage:** เก็บต้นฉบับดิบ (Raw HTML/JSON หรือ Filtered Text Evidence) ลง Staging DB / Storage ก่อนล้างข้อมูล เพื่อให้แก้กฎ Parser/Cleansing และ **Replay ย้อนหลังได้โดยไม่ต้องยิงเว็บปลายทางซ้ำ**
  3. **Data Cleansing & Deterministic Quality Gate (Silver):** สกัด → ล้างข้อมูล → แปลงมาตรฐาน → ตรวจ Schema/Quality Gate (ข้อมูลเสียส่งเข้า **Quarantine / DLQ + Alert** ห้ามปนเข้า Production)
  4. **Clean Production DB (Gold):** Upsert ข้อมูลสะอาดเข้าคลังหลัก พร้อม Change Log / Transactional Outbox (สำหรับ REST API, Cursor Replay, Kafka หรือ BI/AI)

======================================================================
3. MANAGEMENT & CONTROL CONSOLE UI (หน้าจอบริหารจัดการและควบคุม)
======================================================================
ต้องสร้างหน้าเว็บบริหารจัดการ (**Crawler Monitor & Control Console**) ที่ใช้งานจริงได้ครบวงจร โดยมีองค์ประกอบและพฤติกรรมบังคับดังนี้:

### 3.1 ศูนย์ควบคุม Crawler แบบ Real-Time (Live Control Toolbar)
- **Live Telemetry Stream:** อัปเดตสถานะอัตโนมัติผ่าน **WebSocket หรือ SSE ทุก 2 วินาที** พร้อม **HTTP Polling Fallback (ทุก 3 วินาที)** เมื่อสายหลุด และแสดงสถานะการเชื่อมต่อชัดเจน (`● Live` / `Polling สำรอง` / `ข้อมูลเก่า >10s` / `ออฟไลน์`)
- **สถานะซื่อสัตย์ (Honest Status):** หากกดรันคิวแล้วแต่ยังไม่มี Worker ออนไลน์ ต้องขึ้นป้ายชัดเจนว่า **“รอ Worker — ยังไม่ได้เริ่มดึง”** ห้ามแสดงเหมือนกำลังดึงอยู่
- **ปุ่มควบคุมหลัก (ทุกคำสั่งต้องส่ง `controlVersion` ทำ Compare-And-Swap / Optimistic Lock ป้องกันแอดมิน 2 คนกดชนกัน):**
  - `▶ Play / เริ่มรอบใหม่` (หรือ `▶ Resume / ทำต่อ` เมื่ออยู่สถานะ `paused`): สร้างรอบใหม่ด้วย Settings ล่าสุด หรือเดินต่อจากคิวเดิมเมื่อ Resume
  - `Ⅱ Pause`: หยุดไม่ให้ Worker รับงานใหม่ แต่ปล่อยให้งานที่กำลังดึงอยู่ (`in-flight`) จบและบันทึกผลให้เรียบร้อย
  - `■ Stop & Drain` (**ต้องมีกล่องยืนยัน 2 ชั้น**): ยกเลิกงานรอคิวทั้งหมด (`pending → cancelled`), รอให้ Browser/Worker ที่กำลังทำงานอยู่จบอย่างปลอดภัย (Drain) แล้วทิ้งผลของหน้าที่ค้าง (ข้อมูลที่บันทึกสำเร็จแล้วต้องอยู่ครบ!)
- **ปรับจำนวน Bot กลางรอบโดยไม่เสีย Cursor (`Live Parallelism Resize`):**
  - เมื่ออยู่สถานะ `paused` และ `running == 0` ให้ผู้ดูแลปรับ `parallelBots` (`1–8`) สำหรับรอบปัจจุบันได้ทันทีโดยยังคง `runId`, คิวที่เหลือ, Source Cursors และยอดสะสมเดิมครบถ้วน

### 3.2 หน้าจอตั้งค่า Config แบบยืดหยุ่น (Dynamic Settings Panel)
- **กฎความปลอดภัย Settings:** ค่า Settings ที่บันทึกใหม่มีผลกับ **“รอบใหม่ (Next Run)”** เท่านั้น ไม่แอบเปลี่ยนค่าระหว่างรอบที่กำลังทำงาน/พักอยู่ พร้อมปุ่ม `คืนค่าที่บันทึกไว้` และส่วนขยายดู `ค่าของรอบที่กำลังทำงาน (runSettings)`
- **พารามิเตอร์ที่ต้องปรับได้จากหน้าจอ (พร้อม strict validation + ค่า min/max และคำอธิบาย):**
  1. **Concurrency & Timing:** `parallelBots` (`1–8`), `delayMs` (`1,000–60,000 ms`), `jitterMs` (`0–5,000 ms`), `timeoutMs` (`10,000–120,000 ms`), `renderDelayMs` (`500–10,000 ms`), `maxRetries` (`0–3`), `noiseProfile` (`quiet | balanced | aggressive`)
  2. **Crawl Scope & Mode:** `itemsPerSource` (รอบจำกัด) หรือเปิดโหมด **Continuous Linked-Page Mode** (`continuous` + `rescanMinutes` `30–1,440 นาที` ไต่หน้าถัดไปจนจบทุกหมวดแล้ววนตรวจรายการใหม่ตามรอบ โดยข้าม ID ที่เคยเก็บแล้ว)
  3. **Sources & Operator Group:** ติ๊กเลือก/ยกเลิกแหล่งข้อมูลที่ต้องการดึง, มีปุ่ม Preset แนะนำ, แสดงกลุ่ม **Operator Group** (แหล่งที่อยู่เครือข่าย/เจ้าของเดียวกันจะถูกบังคับต่อคิวและแชร์ Cooldown ร่วมกันอัตโนมัติ)
  4. **Proxy & Network Routing Config:** สวิตช์เปิด/ปิด `useProxy` → เลือกโหมด `auto_public` (ดึงและ Probe อัตโนมัติ) หรือ `custom` (ช่อง Textarea ใส่รายการ Private/ISP/Residential HTTP/SOCKS5 ทีละบรรทัด พร้อมปุ่ม Test Proxy และซ่อนรหัสผ่านเป็น `***:***`) + สวิตช์ `robotsPolicy` (`enforce | audit`) + โหมด TOR `socks5h://` (เฉพาะงาน OSINT)

### 3.3 ดาวน์โหลด Portable Worker เพื่อติดตั้งบนเครื่องใดก็ได้ + จับคู่สิทธิ์ & Fleet Telemetry
- **ส่วน “ติดตั้งหรืออัปเดต Crawler Worker” บนหน้าจอ (Deploy on Any Machine / ISP / VPS — สไตล์ Bestland):**
  - **ปุ่มดาวน์โหลด Standalone Worker ไฟล์เดียวจบ** (เช่น `/downloads/<project>-crawler-worker.pyz` หรือ `.mjs` bundled ไฟล์เดียว ไม่ต้อง `git clone` และไม่ต้องติดตั้ง repo ทั้งก้อน) พร้อมสคริปต์ Build และ Test ตรวจว่าไฟล์ดาวน์โหลดตรงกับโค้ดล่าสุดเสมอ
  - **คำสั่ง Copy-Paste 2 ขั้นตอนพร้อม Origin ปัจจุบันอัตโนมัติ (`window.location.origin`):**
    1. `worker setup <https://current-origin>` — สร้างไฟล์ `.env.crawler-worker.local` (สิทธิ์ `chmod 0600` / Git-ignored), สุ่ม Bearer Token เก็บเฉพาะบนเครื่องปลายทาง, **ปฏิเสธการเขียนทับหากโฟลเดอร์นั้นผูกกับ Environment อื่นแล้ว** (ป้องกันยิงสลับ Staging ↔ Production) และพิมพ์ **Pairing URL + Worker ID + SHA-256 Fingerprint 64 ตัวอักษร** (ไม่พิมพ์ Secret)
    2. เปิดลิงก์ Pairing (หน้าจอ Auto-fill `workerId` และ `fingerprint` จาก `?worker=...&fingerprint=...` ให้ทันที แต่**ห้ามอนุมัติอัตโนมัติจากการเปิดลิงก์** ต้องให้แอดมินตรวจสอบและกดยืนยัน) จากนั้นรัน `worker run` — ใช้ **Outbound HTTPS Polling** จึง**ไม่ต้องเปิด Port ขาเข้าและไม่ต้องมีรหัส Database** นำไปวางบนเครื่องออฟฟิศ, เครื่องเน็ต ISP บ้าน หรือ Cloud VPS ใดๆ ก็ได้ทันที
  - **Zero-Downtime Worker Update:** อธิบายและรองรับขั้นตอนอัปเดตแบบไม่เสียการจับคู่เดิม (`กด Pause → รอ running == 0 → หยุด Worker เก่า → แทนที่เฉพาะไฟล์ Worker ที่ดาวน์โหลดใหม่ในโฟลเดอร์เดิม → รันใหม่แล้วกด Resume`)
- **Live Worker Cards:** แสดง Worker ทุกตัวที่เชื่อมต่อ, สถานะออนไลน์/ออฟไลน์ (`lastSeen < 20s`), ความจุ Bot (`capacity`), URL ที่กำลังดึงอยู่ ณ วินาทีนั้นพร้อมเวลาที่ผ่านไป (`elapsed seconds`), และ **Live Proxy Pool Stats** (`active/total`, `avgLatencyMs`, `mode`) ที่รายงานมากับ Heartbeat
- **Explicit SHA-256 Fingerprint Pairing & Revocation:**
  - หน้าจอมีฟอร์ม **จับคู่ Worker (`pair-worker`)** ด้วย `workerId` (`A-Za-z0-9_-`, 1–80 ตัวอักษร ห้ามมีจุด/ช่องว่าง/ชื่อสงวน) + `SHA-256 fingerprint` 64 ตัวอักษร (ไม่ใช่ Secret Token จริง!) และปุ่ม **เพิกถอนสิทธิ์ (`revoke-worker`)** พร้อม Audit Log
  - แยกสิทธิ์ขาดจากกัน: Worker Token ใช้ได้เฉพาะ Poll/Heartbeat/ส่งผลลัพธ์ **ห้ามสั่ง Play/Pause/Stop หรือแก้ Settings**; หน้าจอ Admin ห้ามส่ง Secret, Hash หรือ Lease Token กลับไปให้ฝั่ง Browser

### 3.4 แผงซ่อมงานพัง (Failed-Item Repair, Resweep & Cooldown Panel)
- แยกหมวดหมู่รายการไม่สำเร็จชัดเจน: `timeout`, `network`, `http_5xx`, `empty_page`, `lease_expired`, `parser_error`, `no_listings`, `controller_rejected` (**ซ่อมได้ / Repairable**) vs `http_404`, `identity_mismatch` (**ถาวร / Permanent**) และแยก **`blocked` (401/403/CAPTCHA)** ออกต่างหาก (**ห้ามนำกลับมาซ่อมอัตโนมัติ**)
- ปุ่มควบคุมบนหน้าจอ:
  - **`ซ่อมรายการที่ไม่สำเร็จ (repair-failed)`:** เลือกซ่อมทุกแหล่งหรือเฉพาะแหล่งได้ (ส่งเข้าคิวซ่อมเป็น Batch เช่น สูงสุด 120 รายการ และลบ Failure Record อัตโนมัติเมื่อสำเร็จ)
  - **`สแกนซ่อมรายการเก่า (resweepArchived)`:** สแกนแหล่งที่ไม่ถูกบล็อกโดยข้ามรายการที่เคยบันทึกแล้ว
  - **`ล้างรายการถาวร (dismiss-failed)`:** ล้างรายการ 404/ID ไม่ตรงที่ตรวจสอบแล้ว
- **Consecutive-Failure Cooldown:** เมื่อแหล่งใดพังติดกัน `5 / 10 / 15+` ครั้ง สั่งพักแหล่งนั้นอัตโนมัติ `15 / 30 / 60 นาที` แทนการเผาคิวทิ้ง

### 3.5 แดชบอร์ด KPI, คิวงาน, ตรวจสอบข้อมูล/DLQ และประวัติกิจกรรม
- **Metric Cards & Progress Bar:** `กำลังดึง`, `รอคิว`, `สำเร็จ`, `ไม่สำเร็จ`, `ถูกปิดกั้น`, `บันทึกรายละเอียดแล้ว`, `อัตราสำเร็จ = S / (S + F + Blocked)` (ไม่รวมรอคิว/ยกเลิก), `Throughput (หน้า/นาที)`, `Effective Parallel / Target Bots`
- **ตารางคิวงาน (Queue Table):** กรองตามสถานะและแหล่งข้อมูลได้ แสดง URL, ประเภท (`list/detail`), สถานะ, จำนวนครั้ง, HTTP Status และข้อความล่าสุด
- **Data & Quality Review Inspector:** ค้นหาและดูข้อมูลที่ดึงได้ (Gold), ตรวจสอบคิว `review/DLQ` พร้อมปุ่มจัดการ URL Policy (`normal / discovery_only / blocked`), เปิดดู Raw HTML Evidence แบบ **Escape XSS 100%** (ไม่ execute script/ไม่โหลดรูปแฝง) และปุ่ม **Export CSV / JSON**
- **Event Timeline & Run History:** แสดง Log กิจกรรมล่าสุด 100 รายการ + ประวัติรอบการทำงานย้อนหลัง (`history`) พร้อมระบบสิทธิ์ RBAC (`Super Admin / Operator / Viewer`)

======================================================================
4. UNIFIED CONNECTOR PROTOCOL & FINOPS ESCALATION LADDER
======================================================================
1. **แยก `Source` ออกจาก `Content`:**
   - `Source` = ทะเบียนการติดตาม (`url`, `source_type`, `url_kind`: `item|feed|listing|sitemap|page|channel|playlist|account`, `schedule`, `timezone_hint`, `credential_ref` รูปแบบ `file:NAME` ห้ามเก็บ Token ดิบ, สถานะ `draft|active|paused|needs_credentials|unsupported|archived`)
   - `Content` = เนื้อหาที่ดึงได้ พร้อมประวัติ `version`, `aliases` และ `media_urls`
2. **มาตรฐาน Connector Interface เดียวกันทุกแหล่ง:**
   - `probe(source)`, `discover(source, cursor)` (บันทึก discovered item jobs ลงคิวแบบ durable *ก่อน* เลื่อน cursor), `fetch(source, item_ref)` (รองรับ `ETag` / `If-Modified-Since` → `not_modified`), `normalize(source, payload)` (คืน Pydantic contract + warnings), `refresh_media(source, content)`
3. **FinOps Escalation Ladder (วัดต้นทุนเป็น Cost per 1,000 Valid Records):**
   - **Tier 1:** Official API / RSS 2.0 / Atom 1.0 / XML Sitemap
   - **Tier 2:** Safe HTTP (`httpx`) + JSON-LD / OpenGraph / Semantic DOM / HTML Table (เร็วกว่า Browser 30x)
   - **Tier 3:** `curl_cffi` (Chrome TLS impersonation) + Dynamic Proxy Pool
   - **Tier 4 (ใช้เฉพาะ SPA ที่จำเป็นและจำกัด Budget):** Headless / Cloud Browser (`Playwright` / `Steel Browser` — 1 Browser Instance ต่อ 1 Slot, จำกัด 2GB RAM/Slot) **ต้องครอบด้วย `BrowserSubrequestGuard` เสมอ**:
     - บล็อก `image`, `media`, `font`, `imageset`, `websocket`, `eventsource` (ประหยัด Proxy GB 75–85% และเร็วขึ้น 3x)
     - บล็อก scheme อันตราย (`data:`, `blob:`, `file:`, `javascript:`, `chrome:`)
     - ตรวจ SSRF ทุก subrequest + จำกัด timeout และ max scroll depth + **Zero Binary Persistence**

======================================================================
5. DURABLE QUEUE, WORKER FLEET & CONCURRENCY ENGINEERING
======================================================================
สร้างระบบคิวงานที่ทนทานต่อการล่มบน PostgreSQL (`SELECT ... FOR UPDATE SKIP LOCKED` และ commit ทันที *ก่อน* เริ่มทำ Network I/O) หรือ SQLite WAL (กรณีเครื่องเดียว):

1. **Strict Job State Machine:** `queued` → `running` → `succeeded | deferred | failed | blocked | cancelled` (และ `failed → queued` เฉพาะผ่านคำสั่ง `repair-failed`)
2. **Lease + Heartbeat + Monotonic Fence Token:**
   - ทุกงานมี `lease_token`, `lease_owner`, `lease_expires_at` และ `fence_token += 1`
   - หาก Worker ตาย/หลุดจน Lease หมดอายุ ระบบกู้คืนงานอัตโนมัติ; หาก Worker เก่าฟื้นมาส่งผลช้าต้องถูกดีดด้วย `FencingTokenError` (`409 Conflict`) **ห้ามเขียนทับงานใหม่**
   - ก่อน Commit ผลลัพธ์ต้องตรวจ Stop Race และ Worker Revocation ซ้ำอีกรอบเสมอ
3. **Idempotency Key ทั้งขา Enqueue และขา Save DB:**
   - ตั้ง `UNIQUE` constraint บน `idempotency_key` ทั้งตารางคิวงานและตารางข้อมูล + ใช้ `ON CONFLICT DO NOTHING / DO UPDATE` (Upsert) เพื่อรับประกันว่าไม่มีงานซ้ำและไม่มีแถวข้อมูลเบิ้ลแม้เกิด Retry
4. **Multi-Queue Isolation, Outbound Polling & Slot Lock:**
   - แยกคิว `daily` ออกจาก `backfill`
   - **Outbound Polling:** Worker ยิง HTTPS ออกไปถามงานทุก 3 วินาที (ไม่ต้องเปิด Port ขาเข้า ทะลุ NAT/Firewall ปลอดภัย)
   - **Slot Lock & Quarantine:** 1 Browser ต่อ 1 Slot — หาก Browser ค้างให้กักกันเฉพาะ Slot นั้นไม่กระทบ Slot อื่น
5. **Per-Domain Rate Limiter, Operator Pacing & Smart Retry:**
   - **Operator Group Serialization + Random Jitter:** นับเวลาพัก `delayMs + jitterMs` *หลัง* คำขอก่อนหน้าจบลง
   - `429` / `503` / `5xx` / Timeout → อ่าน `Retry-After` (วินาที & HTTP-date) + Exponential Backoff + Jitter + Cooldown + หมุน Proxy
   - `401` / `403` / Cloudflare Turnstile / DataDome / reCAPTCHA / hCaptcha / Paywall → หยุด Retry ทันที บันทึก `blocked` / `needs_credentials` / `partial` อย่างซื่อสัตย์ (**ห้ามเขียนโค้ดบายพาส CAPTCHA/Paywall**)
   - `404` / `410` → `not_found` (ห้ามตีความ `403`/Timeout ว่าต้นทางลบข้อมูล)

======================================================================
6. DYNAMIC PROXY POOL & OPTIONAL TOR ROUTING
======================================================================
- รองรับทั้ง `auto_public` (ProxyScrape / GitHub lists + กรอง `require_public_ip` ปฏิเสธ Private/Loopback/CGNAT) และ `custom` (Datacenter / ISP Static Res. / Residential P2P / Mobile 4G-5G)
- แปลง `socks5://` → **`socks5h://` เสมอ** (Remote DNS ป้องกัน DNS Leak) + ใส่ **`httpcore` SOCKS5 Timeout Guard** กัน socket ค้างไม่จำกัดเวลา
- Concurrent TLS Probe (`/cdn-cgi/trace`) เก็บ `exit_ip`, `country`, `latency_ms` + LRU/Round-Robin + Sticky Session + Quarantine 120s + **Mask `user:pass` เป็น `***:***`** ทุกจุด
- TOR 3-Hop (`socks5h://127.0.0.1:9050`) ใช้เฉพาะงาน Privacy/OSINT/`.onion` เท่านั้น + บังคับ HTTPS + `SIGNAL NEWNYM` เมื่อเจอ Exit Block

======================================================================
7. MULTI-LAYER EXTRACTION, DATA CLEANSING & DETERMINISTIC QUALITY GATE
======================================================================
1. **Multi-Layer Extraction:** JSON-LD → OpenGraph → Semantic Main DOM (ตัด `script/style/nav/footer/aside/ad-/sponsor/sidebar/comment`) → HTML Table
2. **Conservative URL Identity & Media URLs:**
   - Normalize host aliases (`twitter.com → x.com`, `m.wikipedia.org`) และตัดเฉพาะ tracking params (`utm_*`, `fbclid`, `gclid`, `dclid`, `msclkid`) + คำนวณ `SHA-256` Content Hash
   - Media URL: เก็บเฉพาะ absolute HTTP(S) URL ในขอบเขตเนื้อหา, ตัด `data:`/`blob:`, **ห้ามตัด query params ออกจาก Media URL** (กัน Signed URL พัง)
3. **Thai & Global Normalization:**
   - Unicode NFC + ล้าง control chars + แปลงวันที่ พ.ศ. (`ปี > 2400` ให้ `-543`) เป็น ISO-8601 UTC (`timestamptz`) พร้อมเก็บ `original_date` + `warnings` (*ห้ามเดาเวลา `00:00:00` เมื่อต้นทางไม่มีเวลา*) + แปลงราคา/หน่วยไทย (`฿`, `ไร่-งาน-ตร.ว.`) + **Mask/Strip PII (PDPA/GDPR)** ตั้งแต่ชั้น Cleansing
4. **Deterministic Quality Gate (ไม่ใช้ AI / Token Cost = 0):**
   - แยก `page_type` (`article|listing|data|utility|unknown`), `quality_status` (`accepted|rejected|review|unassessed`), `fetch_outcome` และ `url_policy` (`normal|discovery_only|blocked`)
   - **ห้ามถือ HTTP 200 เป็น Success ทันที:** คัดทิ้งหน้าว่าง/Placeholder (`"No text content available"`, `"Untitled"`) เข้า `rejected/review/DLQ` พร้อม `rule_version` และเหตุผล; และ **Refetch ที่พังห้ามเขียนทับข้อมูลดีเดิมด้วยค่าว่าง**

======================================================================
8. DEFENSE-IN-DEPTH CYBER SECURITY & LEGAL COMPLIANCE (ห้ามละเว้น)
======================================================================
1. **SSRF Defense ทุก Hop & Subrequest:** อนุญาตเฉพาะ `http/https`, ปิด Auto-Redirect แล้วเดินเองทีละ Hop (สูงสุด 5 Hops) พร้อมเช็ก DNS ใหม่ทุก Hop บล็อก RFC 1918, Loopback, CGNAT `100.64.0.0/10`, Cloud Metadata `169.254.169.254`, IPv6 ULA/Link-Local, **IPv4-mapped IPv6 (`::ffff:127.0.0.1`)** และ Hostname ต้องห้าม (`localhost`, `metadata.google.internal`, `instance-data`)
2. **Size Cap & Decompression Bomb Guard:** Streaming limit `10 MB` + ตรวจอัตราขยาย gzip/deflate แบบ incremental ตัดทันทีหากเกิน `50:1`
3. **XXE Defense:** ปฏิเสธ `<!DOCTYPE` / `<!ENTITY` ก่อน Parse XML (RSS/Atom/Sitemap)
4. **RFC 9309 `robots.txt` Engine:** รองรับ Longest-Match, Allow tie-break, `*`, `$`, `Crawl-delay`, TTL cache และกฎ 2xx=parse / 4xx=allow / 5xx=disallow
5. **Security Hygiene:** ไม่ใส่ raw upstream body ใน exception message, ปฏิเสธ cross-origin mutations บน Admin API, และ Escape HTML ใน Evidence Viewer 100%

======================================================================
9. EVENT DELIVERY, DEPLOYMENT & MANDATORY TEST SUITE
======================================================================
1. **Delivery & Ops:** REST API (FastAPI + OpenAPI + Cursor Pagination + CSV/JSON Export), Endpoint ดาวน์โหลด Portable Standalone Worker (`/downloads/...`) พร้อม build script, Commit-ordered `ChangeEvent` + **Transactional Outbox** (โหมด Enterprise), Structured JSON Logs, `Dockerfile` / `docker-compose.yml` (ตรึงเวอร์ชัน image ห้ามใช้ `latest`) และ Local Mock Sandbox สำหรับทดสอบได้ทันที
2. **Automated Tests (`pytest` + UI/API checks — ต้องรันผ่าน 100% ก่อนส่งมอบ):**
   - SSRF (IPv4/IPv6/IPv4-mapped + 302 redirect เข้า Metadata IP)
   - Response > 10MB & Gzip Bomb (> 50:1) & XXE XML
   - RFC 9309 `robots.txt` (longest-match, tie-break, `*`/`$`, 4xx/5xx)
   - Control Plane State Machine: `Play / Pause / Resume / Stop & Drain`, CAS `controlVersion` conflict, Pause-then-Resize `parallelBots` preserving cursors, Portable Worker `setup`/download artifact freshness, SHA-256 Pairing & Revocation (และห้าม Worker สั่ง Admin actions)
   - Lease Expiry Recovery + `FencingTokenError` (409) + `Idempotency-Key` duplicate suppression
   - `429/503` Retry-After Backoff & Consecutive-Failure Cooldown vs `403/CAPTCHA` Honest `blocked` (ไม่ซ่อมซ้ำ)
   - Failed-Item `repair-failed`, `dismiss-failed`, Thai Date/Quality Gate (คัดทิ้ง Placeholder, Refetch ไม่ทับของดีเดิม), `BrowserSubrequestGuard` zero-binary
   - End-to-End Smoke Test ครบวงจรตั้งแต่กด Play บน Control Plane → Worker Fetch → Raw Bronze → Cleanse → Gold DB → Export API

**ขั้นตอนการทำงานของคุณ:**
1. สรุป **Architecture Blueprint + Data Schema + Control Console Wireframe + Module Tree** ให้ดูก่อนลงมือเขียนโค้ด
2. พัฒนาทีละชั้นอย่างเป็นระเบียบ (Core Security & Contracts → Storage & Durable Queue → Control Plane API & Worker Pairing → Connectors / Proxy / Browser → Cleansing & Quality Gate → Management & Control Console UI → Automated Tests)
3. รัน `pytest` และ Linter/Typecheck (`ruff` / `mypy` / `tsc`) ยืนยันผ่าน 100% พร้อมสรุปวิธีรันใช้งานจริง
````
