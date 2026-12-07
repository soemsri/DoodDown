# Quick-Start Prompt — สร้าง Lean Production Crawler พร้อมหน้าจอ Config และปุ่มควบคุม Play / Pause / Stop

> **เหมาะสำหรับ:** โปรเจกต์ขนาดเล็กถึงกลาง (1–20 เว็บ, รันเครื่องเดียวด้วย Python + SQLite WAL/PostgreSQL) ที่ต้องการเครื่องมือดึงข้อมูลพร้อมใช้เร็ว แต่ยังคงมาตรฐานความปลอดภัย เสถียรภาพ และการควบคุมระดับ Production จาก **DoodDown + NewsSweeper + Bestland**

## วิธีใช้งาน
1. คัดลอกข้อความในกรอบด้านล่างไปวางใน AI Coding Agent (Antigravity, Claude Code, Cursor, Gemini)
2. แก้เฉพาะส่วน **`[โจทย์ของคุณ]`** 3 บรรทัดแรก แล้วสั่งสร้างระบบได้เลย

---

````markdown
คุณคือ Senior Web Extraction & Full-Stack Engineer จงสร้างระบบ Web Crawler & Data Pipeline ภาษา Python 3.12 (FastAPI + httpx + Pydantic + SQLite WAL หรือ PostgreSQL) พร้อม **หน้าเว็บควบคุมและตั้งค่า (Crawler Control Dashboard)** ในตัว

======================================================================
โจทย์ของคุณ (แก้ 4 บรรทัดนี้ก่อนสั่งรัน)
======================================================================
- ชื่อเครื่องมือ: [เช่น PriceRadar / NewsCollector]
- เว็บ/แหล่งข้อมูลเป้าหมาย: [ระบุ URL หรือรายชื่อเว็บที่ต้องการดึง]
- ฟิลด์ที่ต้องการเก็บ: [เช่น title, body, price, currency, published_at, image_urls, source_url]
- รูปแบบส่งออกที่ต้องการ: [เช่น ดูบนเว็บ + Export CSV/JSON + REST API]

======================================================================
ข้อกำหนดสถาปัตยกรรมและหน้าจอควบคุม (บังคับครบทุกข้อ)
======================================================================
1. **หน้าจอบริหารจัดการและควบคุม Crawler (Web Control Console — สไตล์ Bestland + DoodDown):**
   - **แผงควบคุมสด (Real-Time via SSE/WebSocket พร้อม Polling Fallback):**
     - ปุ่ม **`▶ Play / Resume`**, **`Ⅱ Pause`** (หยุดรับงานใหม่แต่รอหน้าปัจจุบันจบ), **`■ Stop & Drain`** (มีกล่องยืนยัน ยกเลิกคิวรอและรอหน้าปัจจุบันจบอย่างปลอดภัย), และ **`🔧 Repair Failed`** (ดึงเฉพาะรายการที่พังกลับมาซ่อม ยกเว้นรายการที่ถูก `blocked` และ `404`)
     - ปรับจำนวน **Workers / Parallel Bots (`1–8`)** และ **Noise Profile (`quiet / balanced / aggressive`)** ได้จากหน้าจอ (และหากไม่มี Worker ออนไลน์ต้องแจ้งชัดว่า "รอ Worker")
   - **หน้าจอตั้งค่า Config (`Settings`):**
     - แก้ไข/เพิ่ม/ปิด-เปิด **Sources (URL เป้าหมาย)**, ตั้งค่า `delayMs`, `jitterMs`, `timeoutMs`, `maxRetries`, `robotsPolicy (enforce/audit)`, โหมดรอบจำกัด vs วนดึงต่อเนื่อง (`rescanMinutes`)
     - ตั้งค่า **Proxy Panel:** สวิตช์เปิด/ปิด Proxy, เลือกโหมด `auto_public` หรือ `custom` (กรอก HTTP/SOCKS5 ทีละบรรทัดพร้อมปุ่มทดสอบ และซ่อนรหัสผ่านเป็น `***:***`)
     - ค่า Settings ที่แก้ใหม่ใช้กับ **"รอบใหม่"** เท่านั้น ไม่แอบเปลี่ยนค่าระหว่างรอบที่กำลังรัน
   - **ดาวน์โหลด Portable Crawler Worker (ติดตั้งบนเครื่องใดก็ได้ — สไตล์ Bestland):**
     - มีส่วน **“ติดตั้งหรืออัปเดต Worker”** บนหน้าจอพร้อมปุ่มดาวน์โหลดไฟล์ Standalone Worker ไฟล์เดียวจบ (`/downloads/<project>-crawler-worker.<ext>` ไม่ต้อง `git clone`) + คำสั่ง 2 ขั้นตอน (`setup <origin>` สร้าง `.env.crawler-worker.local` พร้อมพิมพ์ Pairing URL & SHA-256 Fingerprint 64 ตัวอักษร → แอดมินกด **อนุมัติ Worker** บนหน้าจอ → รัน `run` แบบ Outbound HTTPS Polling โดยไม่ต้องเปิด Port ขาเข้าและไม่ต้องใช้รหัส DB; รองรับปุ่มเพิกถอนสิทธิ์ และอัปเดตไฟล์ใหม่ได้โดยไม่ต้อง Pair ซ้ำ)
   - **แดชบอร์ดติดตามผล & ตรวจข้อมูล:**
     - แสดง Metric Cards (`กำลังดึง`, `รอคิว`, `สำเร็จ`, `ไม่สำเร็จ`, `ถูกปิดกั้น`, `Success Rate = S / (S + F + Blocked)`), Progress Bar, Live Worker Heartbeat & URL ที่กำลังดึง, ตารางคิวงาน (กรองตามสถานะ/เว็บได้), Event Log ล่าสุด และหน้าตรวจดูข้อมูลที่ดึงได้ + DLQ + ปุ่ม **Export CSV / JSON**

2. **สถาปัตยกรรม ELT (Bronze → Silver → Gold) & Durable Queue:**
   - แยก Control Plane API, Durable Queue (`idempotency_key` แบบ `UNIQUE`, `lease_token`, `fence_token` กัน Worker เก่าเขียนทับด้วย `409`), Worker Pool (แยกจาก API ไม่ให้ค้างทั้งระบบ), **Raw Storage (เก็บ HTML/JSON ดิบก่อน Cleanse เพื่อ Replay ได้โดยไม่ต้องยิงเว็บซ้ำ)**, Data Cleansing + DLQ และ Clean DB (`UPSERT`)

3. **FinOps Escalation Ladder (เลือกวิธีเบาและคุ้มสุดก่อนเสมอ):**
   - ใช้ API/RSS/Sitemap → `httpx` + JSON-LD/OpenGraph/DOM/Table → `curl_cffi` + Proxy → `Playwright` (เฉพาะหน้า SPA ที่จำเป็นจริง โดยต้องมี **`BrowserSubrequestGuard`** บล็อก `image/font/media/websocket` ลดแบนด์วิดท์ Proxy ~80% และไม่เซฟไฟล์รูปลงดิสก์)

4. **Proxy, Rate Limiter & Honest Error Handling:**
   - บังคับแปลง `socks5://` เป็น **`socks5h://`** (Remote DNS ป้องกัน DNS Leak) + ใส่ **`httpcore` SOCKS5 Timeout Guard** กันค้าง + ซ่อนรหัสผ่าน Proxy ใน Log/UI
   - Per-Domain Rate Limiter + Operator Pacing (`delayMs + jitterMs` นับหลังคำขอจบ) + เคารพ `Retry-After` (`429/503` → Exponential Backoff + พักโดเมน; `401/403/CAPTCHA/Turnstile/Paywall` → หยุดทันทีลงสถานะ `blocked` โดยไม่บายพาส)

5. **Data Cleansing & Deterministic Quality Gate (ไม่ใช้ AI):**
   - แปลงวันที่ พ.ศ.→ค.ศ. เป็น ISO-8601 UTC, ทำ `SHA-256` dedup, Mask ข้อมูลส่วนบุคคล (PDPA), **ปฏิเสธหน้าว่าง/Placeholder** (ห้ามถือ HTTP 200 เป็น Success โดยไม่ตรวจเนื้อหา), Refetch พังห้ามทับของดีเดิม และเก็บเฉพาะ Media URL โดยห้ามตัด query params ของ Signed URL

6. **Security & Compliance (ห้ามละเว้น):**
   - **กัน SSRF ทุก Redirect Hop** (เดิน redirect เองไม่เกิน 5 hops บล็อก `127.0.0.0/8`, `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `100.64.0.0/10`, `169.254.169.254`, `::1`, `::ffff:127.0.0.1`)
   - จำกัดขนาด Response `10 MB` + กัน **Gzip Decompression Bomb (50:1)** + กัน **XXE (`<!DOCTYPE`/`<!ENTITY`)** + ตรวจ **`robots.txt` (RFC 9309)** + Escape HTML ในหน้าดูข้อมูลดิบกัน XSS

7. **Local Sandbox & Automated Tests (`pytest`):**
   - สร้าง Mock Target Server ในตัวสำหรับทดลองกด Play/Pause/Stop/Repair ได้ทันทีโดยไม่ต้องยิงเว็บจริง
   - เขียนและรัน `pytest` ยืนยันครบ: SSRF, Gzip Bomb, XXE, `robots.txt`, `Play/Pause/Stop & Drain`, Portable Worker Download + SHA-256 Pairing/Revocation, Fencing Token, Idempotency, `429/503` Retry vs `403` Blocked, Thai Date/Quality Gate และ E2E Flow ให้ผ่าน 100% ก่อนส่งมอบพร้อมคำสั่งรันใช้งาน
````
