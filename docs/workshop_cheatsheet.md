# ✦ ใบงานปฏิบัติการและโพยสรุป 1 หน้า — "มหาเวทย์ดูดดาว" (DoodDown Workshop)

> **สำหรับผู้เข้าอบรม 20 ท่าน (แบ่ง 4 ทีม × 5 คน)**  
> **ซอฟต์แวร์ฝึกปฏิบัติ:** `DoodDown Studio` (`http://127.0.0.1:5678`)

---

## อุ่นเครื่อง 3 นาที: ทำด้วยมือก่อนสั่ง worker
เปิดฟีดข่าวจำลองที่ http://127.0.0.1:5678/sandbox/news/rss.xml เลือกหนึ่ง `item` แล้วจด **หัวข้อ ______ เวลาเผยแพร่ ______ ลิงก์ ______** เปิดลิงก์เพื่อตรวจหัวข้อกับต้นฉบับ จากนั้นเทียบกับผล Lab 1
> ถ้าเปลี่ยนจากข่าวเป็นโพสต์ของเพจที่เราดูแล จะใช้ฟีดนี้แทนได้ไหม? **ไม่ได้** — ต้องเลือกไฟล์ส่งออกหรือ API ที่เพจมีสิทธิ์ใช้ แต่ยังตรวจหัวข้อ เวลา และลิงก์กับต้นทางแบบเดียวกันได้

## 1. สรุปหัวใจสำคัญ 2 ข้อ (จำให้แม่น!)

| คำถามหลัก | คำตอบแบบกระชับ | ตัวอย่างจริงในองค์กร |
|---|---|---|
| **1. Proxy ทำอะไร?** | ส่งคำขอแทนโปรแกรมผ่านจุดออกเครือข่ายที่กำหนด ไม่เพิ่มสิทธิ์และไม่เพิ่มโควตาที่อนุญาต เมื่อพบ 429 ให้พักและลดความถี่ | เทียบทางตรงกับทางผ่านตัวกลางใน sandbox |
| **1B. TOR คืออะไร & ทำไมต้องใช้?** | เครือข่าย 3-Hop Onion Routing (`Guard → Middle → Exit`) ที่เข้ารหัสซ้อน 3 ชั้น ปกปิดตัวตนสูงสุดและเข้า `.onion` / OSINT ได้ผ่าน `socks5h://127.0.0.1:9050` แต่ช้ากว่า Proxy และ Exit IP มักถูก WAF บล็อก | `Lab 7A` (TOR 3-Hop) เทียบ `Lab 7B` (Direct IP) |
| **2. ทำไมต้องมี Crawler Worker?** | แยกงานดึงข้อมูลออกจาก Web API ด้วย **Durable Queue + Workers 1–8 ตัว** — **ไฟดับไม่หาย (Lease Recovery)**, **ไม่เขียนทับกัน (Fence Token)**, **ไม่แช่แข็งทั้งระบบเมื่อเว็บหนึ่งติด 429 (Defer)**, **แยกคิว `daily` จาก `backfill`** | `Bestland` (`run-crawler-worker.mjs`), `NewsSweeper` (`job_service.py`), `ThailandData` (`worker.py`) |

---

## 2. บันไดเลือกเครื่องมือ 4 ระดับ (เริ่มจากฐานเสมอ!)

1. **Tier 1 (เร็วสุด/ถูกสุด):** Official API / RSS 2.0 / Atom 1.0 / XML Sitemap *(ต้องกัน XXE!)*
2. **Tier 2 (เร็วมาก):** Safe HTTP Client + JSON-LD / `__NEXT_DATA__` / Semantic DOM / HTML Table
3. **Tier 3 (ทะลุ TLS Check):** `curl_cffi` จำลอง Chrome TLS Handshake *(ใช้กับเว็บ ก.ล.ต. `market.sec.or.th`)*
4. **Tier 4 (หนักสุด):** Headless Browser (Playwright / Steel Browser) + **BrowserSubrequestGuard** *(บล็อกภาพ/ฟอนต์/วิดีโอ ลด Bandwidth 80%!)*

---

## 3. ภารกิจลงมือปฏิบัติจริง 5 ด่าน (75 นาที)

### ด่านที่ 1 — พิสูจน์พลัง Proxy Pool (15 นาที)
1. ไปที่แท็บ **🎯 Mission Control** กดปุ่ม **Lab 4A: ยิงตรง (ไม่ใช้ Proxy)**
   - บันทึกผล: ผ่าน `200 OK` กี่ครั้ง? เจอ `HTTP 429` กี่ครั้ง?
2. กดปุ่ม **Lab 4B: เปิดใช้ Proxy Pool**
   - สังเกตคอลัมน์ `Exit IP / Proxy` ในตาราง Job Queue — เห็น IP เปลี่ยนกี่ประเทศ? เจอ `429` หรือไม่?
3. เปิดแท็บ **🌐 Proxy Pool Lab** ดูตาราง Latency และความต่างระหว่าง `Trusted` vs `Public`

### ด่านที่ 2 — พิสูจน์ความอึดของ Crawler Worker (15 นาที)
1. ปรับ Slider ด้านบนสุดจาก `Workers: 3` เป็น **`Workers: 6`**
2. กด **Lab 5: Flaky 503 Recovery** — สังเกต Event Stream ว่า Worker จับ `HTTP 503` เป็น `transient` แล้วหน่วงเวลา Retry จนสำเร็จครบ 4/4
3. กด **Lab 2: Multi-Page Property** แล้วลองกดปุ่ม **⏸ Pause** กลางทาง จากนั้นกด **▶ Resume** เพื่อดูว่างานในคิวไม่สูญหาย!

### ด่านที่ 3 — สกัดข้อมูลโครงสร้าง & ส่งออกไฟล์ (15 นาที)
1. กด **Lab 1 (RSS → JSON-LD News)** และ **Lab 3 (SEC Table)**
2. เปิดแท็บ **📦 Extracted Data & Inspector** ตรวจสอบ:
   - โฆษณา `.ad-banner` / `.outbrain-widget` ถูกลบออกหรือไม่?
   - วันที่ `01/12/2569` ในตาราง ก.ล.ต. ถูกแปลงเป็น `2026-12-01` หรือไม่?
   - มี `content_sha256` ป้องกันข้อมูลซ้ำหรือไม่?
3. ทดลองส่ง **Custom Crawl Mission** ใส่ URL ของทีมเองพร้อม CSS Selector แล้วกด **⬇ Export CSV**

### ด่านที่ 4 — ทดสอบเกราะ Security & Ethics (15 นาที)
1. กด **Lab 6: WAF + Robots + SSRF** — ดูสถานะ `blocked` (Turnstile & `robots.txt`) และ `failed` (`169.254.169.254` ถูกบล็อกโดย SSRF Guard)
2. เปิดแท็บ **🛡️ Security & Robots Playground** ทดสอบกดปุ่ม Preset ทั้ง 6 แบบ

### ด่านที่ 5 — แบบฝึกหัด TOR Onion Routing & Exit Block (15 นาที)
1. กดปุ่ม **Lab 7B: ยิงตรงไม่ผ่าน TOR** — บันทึกผล:
   - หน้า `/sandbox/tor-check` แสดง IP อะไร? __________________
   - หน้า `/sandbox/tor-onion-intel` ตอบ HTTP สถานะใด? __________ (เพราะอะไร?)
2. กดปุ่ม **Lab 7A: ดึงข้อมูลผ่าน TOR 3-Hop (`socks5h://127.0.0.1:9050`)** — บันทึกผล:
   - จดเส้นทาง 3-Hop (`Guard → Middle → Exit`) ที่เห็นใน Telemetry Stream: __________________
   - เทียบค่า **Latency (ms)** กับ Lab 4B (Proxy ปกติ): TOR = ______ ms vs Proxy = ______ ms
   - รายการ `item=3` (Flagged Exit Node) ได้สถานะใด? __________ และ `/sandbox/tor-onion-intel` ดึงสำเร็จหรือไม่? __________
3. เปิด **📘 คู่มือเรียน (`course_handbook.html`)** บทที่ 1B & บทที่ 7 แล้วช่วยกันตอบ **Quiz 8 ข้อ (รวมข้อ 7–8 เรื่อง TOR)** ให้ได้คะแนนเต็ม!

---

## 4. กฎเหล็ก 5 ข้อก่อนใช้งานจริงในองค์กร
- [ ] **Rights & ToS:** ตรวจสอบสิทธิ์การเข้าถึงและใบอนุญาตก่อนเปิดแหล่งข้อมูล
- [ ] **RFC 9309 `robots.txt`:** เคารพกติกา Allow/Disallow และ Crawl-delay
- [ ] **PDPA:** ห้ามดูดข้อมูลส่วนบุคคล (PII) โดยไม่มีฐานกฎหมาย
- [ ] **Zero Bypass:** เจอ 401/403/CAPTCHA ให้บันทึก `blocked` ห้ามเจาะหรือบายพาส
- [ ] **Security First:** บล็อก SSRF ทุก Redirect Hop · จำกัดขนาดไฟล์ 10 MB · กัน Gzip Bomb 50:1 · ห้ามส่ง Cookie ผ่าน Public Proxy
