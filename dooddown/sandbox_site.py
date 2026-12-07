"""Built-in Interactive Classroom Sandbox Websites (/sandbox/*).

Allows an instructor teaching 20 employees to demonstrate EVERY real-world web scraping scenario
live and deterministically — even offline or behind strict corporate firewalls:
1. /sandbox/robots.txt                -> RFC 9309 robots rules (allows public paths, disallows /private-admin)
2. /sandbox/news/rss.xml & sitemap    -> NewsSweeper-style RSS/Sitemap discovery -> JSON-LD Thai news articles
3. /sandbox/properties?page=1..3      -> Bestland-style paginated Thai property portal with rel="next"
4. /sandbox/sec-filings               -> Billionaire/TradingAgents-style SEC Form 59 Thai Buddhist Era table
5. /sandbox/rate-limited?item=N       -> REAL per-IP rate limiter (2 req / 10s per Exit IP -> HTTP 429 + Retry-After)
                                         Proves LIVE why Direct IP hits 429 while Proxy Pool Rotation sails through!
6. /sandbox/flaky?item=N              -> Fails first request with HTTP 503, succeeds on retry -> proves Worker resilience!
7. /sandbox/waf-gate                  -> Returns HTTP 403 Cloudflare Turnstile gate -> proves honest 'blocked' detection!
8. /sandbox/private-admin             -> Disallowed by robots.txt -> proves RFC 9309 RobotsGate compliance!
9. /sandbox/tor-check & tor-onion     -> Simulated 3-Hop TOR Onion Routing Lab (Guard->Middle->Exit, Latency, Exit Block & .onion)!
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response

router = APIRouter(prefix="/sandbox", tags=["Classroom Sandbox Lab"])

_STATE_LOCK = threading.Lock()
_IP_WINDOWS: dict[str, list[float]] = {}
_FLAKY_SEEN: dict[str, int] = {}
_SANDBOX_STATS: dict[str, Any] = {
    "rate_limit_requests": 0,
    "rate_limit_429": 0,
    "rate_limit_200": 0,
    "exit_ip_counts": {},
}

SAMPLE_NEWS = [
    {
        "id": "ai-data-pipeline-2026",
        "title": "องค์กรไทยเร่งสร้าง Data Pipeline อัตโนมัติ ลดเวลาวิเคราะห์ตลาดลง 80%",
        "author": "กองบรรณาธิการเทคโนโลยี",
        "published_at": "2026-12-01T09:30:00+07:00",
        "summary": "การผสาน Crawler Worker แบบแยกคิวกับ Dynamic Proxy Pool ช่วยให้ทีมข้อมูลติดตามราคาอสังหาฯ และข่าวสารได้แบบเรียลไทม์",
        "paragraphs": [
            "หลายองค์กรชั้นนำในประเทศไทยเริ่มเปลี่ยนจากการรันสคริปต์ดึงข้อมูลแบบชั่วคราว มาใช้สถาปัตยกรรม Crawler Worker ที่มี Job Queue และ Lease Token เพื่อป้องกันข้อมูลสูญหายเมื่อเกิดเหตุขัดข้อง",
            "จุดเปลี่ยนสำคัญคือการแยก Control Plane ออกจาก Worker Execution Plane ทำให้สามารถขยายจำนวนบอตได้ตั้งแต่ 1 ถึง 8 ตัวตามปริมาณงาน โดยไม่กระทบต่อหน้าเว็บหลักขององค์กร",
            "นอกจากนี้ การใช้ Dynamic Proxy Pool ที่คัดกรองความเร็วผ่าน TLS Endpoint และหมุนเวียน IP แบบ Round-Robin ช่วยลดปัญหา Rate Limit และทำให้การเก็บข้อมูลมีเสถียรภาพสูงกว่า 99%",
        ],
    },
    {
        "id": "thai-property-index-q4",
        "title": "ดัชนีราคาที่ดินและคอนโดกรุงเทพฯ ไตรมาส 4 ปรับตัวสูงขึ้นตามแนวรถไฟฟ้า",
        "author": "ฝ่ายวิจัยอสังหาริมทรัพย์",
        "published_at": "2026-12-02T11:15:00+07:00",
        "summary": "ข้อมูลประกาศขายจริงจาก 10 เว็บพอร์ทัลชี้ให้เห็นความต้องการที่ดินแปลงสวยย่านสุขุมวิทและบางนาเติบโตต่อเนื่อง",
        "paragraphs": [
            "จากการรวบรวมประกาศอสังหาริมทรัพย์กว่า 45,000 รายการด้วยระบบ Multi-Portal Ingestion พบว่าทำเลใกล้รถไฟฟ้าสายสีเหลืองและสายสีส้มมีการปรับราคาเสนอขายเฉลี่ย 6.4% เทียบปีก่อน",
            "ความท้าทายสำคัญของข้อมูลอสังหาฯ คือประกาศซ้ำข้ามเว็บไซต์ ระบบจึงต้องใช้ SHA-256 Content Fingerprinting ร่วมกับการ Normalize หน่วยไร่-งาน-ตารางวาให้เป็นมาตรฐานเดียวกัน",
            "นักวิเคราะห์แนะนำให้ติดตามข้อมูลต่อเนื่องแบบ Continuous Linked-Page Crawl พร้อมระบบตรวจจับรายการที่ถูกถอดออก (HTTP 404/410) เพื่อความแม่นยำของดัชนีราคา",
        ],
    },
    {
        "id": "sec-insider-transparency",
        "title": "จับตาความเคลื่อนไหวแบบรายงาน 59-2 และ 246-2 ของผู้บริหารบริษัทจดทะเบียน",
        "author": "ทีมวิเคราะห์ตลาดทุน",
        "published_at": "2026-12-03T08:00:00+07:00",
        "summary": "ระบบแปลงวันที่พุทธศักราช (พ.ศ.) เป็น ISO-8601 อัตโนมัติช่วยให้นักลงทุนเชื่อมต่อข้อมูล ก.ล.ต. กับราคาหุ้นได้ทันที",
        "paragraphs": [
            "ข้อมูลการซื้อขายหลักทรัพย์ของผู้บริหารที่เผยแพร่บนเว็บไซต์ ก.ล.ต. มักอยู่ในรูปแบบตาราง HTML และใช้ปีพุทธศักราช เช่น 03/12/2569 ซึ่งต้องผ่านขั้นตอน Parsing และ Normalization ก่อนนำเข้าคลังข้อมูล",
            "การเชื่อมต่อกับเว็บไซต์ภาครัฐและสถาบันการเงินจำเป็นต้องเคารพอัตราการเรียกใช้งาน (Rate Limit) และตั้งค่า Noise Profile แบบ Quiet เพื่อไม่ให้สร้างภาระต่อเซิร์ฟเวอร์ต้นทาง",
        ],
    },
    {
        "id": "cyber-ssrf-crawler-defense",
        "title": "SSRF และ Decompression Bomb: ภัยเงียบที่ทีมสร้าง Web Crawler มักมองข้าม",
        "author": "ฝ่ายความมั่นคงปลอดภัยไซเบอร์",
        "published_at": "2026-12-03T14:20:00+07:00",
        "summary": "หาก Crawler ไม่ตรวจสอบ IP ปลายทางทุกครั้งที่มีการ Redirect อาจถูกหลอกให้ยิงเข้าไปอ่าน AWS Metadata 169.254.169.254",
        "paragraphs": [
            "นักพัฒนาจำนวนมากคิดว่าการดึงข้อมูลจากเว็บภายนอกมีความเสี่ยงแค่โดนบล็อก แต่ในความเป็นจริงเว็บไซต์อันตรายสามารถส่ง HTTP 302 Redirect ชี้กลับมายัง 127.0.0.1 หรือ Cloud Metadata Endpoint ได้",
            "แนวทางป้องกันระดับ Production คือการตรวจสอบ DNS Resolution ก่อนเชื่อมต่อทุก Hop, จำกัดขนาดไฟล์ที่ดาวน์โหลดไม่เกิน 10 MB และตรวจสอบอัตราการขยายตัวของ Gzip ไม่เกิน 50:1",
        ],
    },
]

SAMPLE_PROPERTIES = [
    {"id": "BL-1001", "title": "ที่ดินแปลงสวยติดถนนใหญ่ บางนา-ตราด กม.12", "type": "ที่ดิน", "province": "สมุทรปราการ", "price": "48,500,000", "area": "3 ไร่ 2 งาน"},
    {"id": "BL-1002", "title": "คอนโดหรูวิวแม่น้ำเจ้าพระยา เจริญนคร 2 ห้องนอน", "type": "คอนโด", "province": "กรุงเทพมหานคร", "price": "14,900,000", "area": "86 ตร.ม."},
    {"id": "BL-1003", "title": "บ้านเดี่ยวสไตล์โมเดิร์น ราชพฤกษ์-พระราม 5", "type": "บ้านเดี่ยว", "province": "นนทบุรี", "price": "19,200,000", "area": "92 ตร.ว."},
    {"id": "BL-1004", "title": "ที่ดินทำเลทอง ใกล้นิคมอุตสาหกรรมอีสเทิร์นซีบอร์ด", "type": "ที่ดิน", "province": "ชลบุรี", "price": "32,000,000", "area": "5 ไร่ 0 งาน"},
    {"id": "BL-1005", "title": "คอนโดใกล้ BTS อโศก แต่งครบพร้อมผู้เช่า", "type": "คอนโด", "province": "กรุงเทพมหานคร", "price": "8,750,000", "area": "52 ตร.ม."},
    {"id": "BL-1006", "title": "พูลวิลล่าวิวทะเล กะตะ-กะรน ทำเลนักลงทุน", "type": "บ้านเดี่ยว", "province": "ภูเก็ต", "price": "39,800,000", "area": "140 ตร.ว."},
    {"id": "BL-1007", "title": "ทาวน์โฮม 3 ชั้น เอกมัย-รามอินทรา เหมาะทำโฮมออฟฟิศ", "type": "ทาวน์โฮม", "province": "กรุงเทพมหานคร", "price": "11,400,000", "area": "32 ตร.ว."},
    {"id": "BL-1008", "title": "ที่ดินติดถนนนิมมานเหมินท์ ใจกลางเมืองเชียงใหม่", "type": "ที่ดิน", "province": "เชียงใหม่", "price": "65,000,000", "area": "1 ไร่ 1 งาน"},
    {"id": "BL-1009", "title": "อาคารพาณิชย์ 4 ชั้น ย่านเยาวราช-สำเพ็ง", "type": "อาคารพาณิชย์", "province": "กรุงเทพมหานคร", "price": "42,000,000", "area": "24 ตร.ว."},
]


def reset_sandbox_state() -> None:
    with _STATE_LOCK:
        _IP_WINDOWS.clear()
        _FLAKY_SEEN.clear()
        _SANDBOX_STATS["rate_limit_requests"] = 0
        _SANDBOX_STATS["rate_limit_429"] = 0
        _SANDBOX_STATS["rate_limit_200"] = 0
        _SANDBOX_STATS["exit_ip_counts"] = {}


def get_sandbox_stats() -> dict[str, Any]:
    with _STATE_LOCK:
        return {
            "rate_limit_requests": _SANDBOX_STATS["rate_limit_requests"],
            "rate_limit_429": _SANDBOX_STATS["rate_limit_429"],
            "rate_limit_200": _SANDBOX_STATS["rate_limit_200"],
            "exit_ip_counts": dict(_SANDBOX_STATS["exit_ip_counts"]),
        }


@router.get("/robots.txt", response_class=PlainTextResponse)
def sandbox_robots() -> str:
    return (
        "# DoodDown Classroom Sandbox robots.txt (RFC 9309)\n"
        "User-agent: *\n"
        "Allow: /news\n"
        "Allow: /properties\n"
        "Allow: /sec-filings\n"
        "Allow: /rate-limited\n"
        "Allow: /flaky\n"
        "Allow: /tor-check\n"
        "Allow: /tor-onion-intel\n"
        "Disallow: /private-admin\n"
        "Disallow: /internal-secret\n"
    )


@router.get("/news/rss.xml")
def sandbox_news_rss(request: Request) -> Response:
    base = str(request.base_url).rstrip("/")
    items_xml = "\n".join(
        f"""    <item>
      <title>{a['title']}</title>
      <link>{base}/sandbox/news/article/{a['id']}</link>
      <guid>{a['id']}</guid>
      <pubDate>{a['published_at']}</pubDate>
      <description>{a['summary']}</description>
    </item>"""
        for a in SAMPLE_NEWS
    )
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>DoodDown Classroom Thai Tech &amp; Data News</title>
    <link>{base}/sandbox/news</link>
    <description>ฟีดข่าวจำลองสำหรับฝึกหัดระบบ RSS Discovery &amp; Multi-Layer Extraction</description>
{items_xml}
  </channel>
</rss>"""
    return Response(content=xml, media_type="application/xml; charset=utf-8")


@router.get("/news/sitemap.xml")
def sandbox_news_sitemap(request: Request) -> Response:
    base = str(request.base_url).rstrip("/")
    urls = "\n".join(
        f"  <url><loc>{base}/sandbox/news/article/{a['id']}</loc><lastmod>{a['published_at']}</lastmod></url>"
        for a in SAMPLE_NEWS
    )
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
{urls}
</urlset>"""
    return Response(content=xml, media_type="application/xml; charset=utf-8")


@router.get("/news/article/{article_id}", response_class=HTMLResponse)
def sandbox_news_article(article_id: str, request: Request) -> HTMLResponse:
    article = next((a for a in SAMPLE_NEWS if a["id"] == article_id), None)
    if not article:
        return HTMLResponse("<h1>404 Not Found</h1>", status_code=404)
    ld = json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "NewsArticle",
            "headline": article["title"],
            "datePublished": article["published_at"],
            "author": {"@type": "Person", "name": article["author"]},
            "description": article["summary"],
        },
        ensure_ascii=False,
    )
    paras = "\n".join(f"<p>{p}</p>" for p in article["paragraphs"])
    return HTMLResponse(
        f"""<!DOCTYPE html>
<html lang="th">
<head>
  <meta charset="utf-8" />
  <title>{article['title']} | DoodDown News Lab</title>
  <meta property="og:title" content="{article['title']}" />
  <meta property="og:description" content="{article['summary']}" />
  <meta name="author" content="{article['author']}" />
  <script type="application/ld+json">{ld}</script>
</head>
<body>
  <nav>เมนูนำทาง (ควรถูกกรองออกโดย Semantic Extractor)</nav>
  <main>
    <article>
      <h1>{article['title']}</h1>
      <div class="ad-banner">โฆษณาโปรโมชั่น (Noise — ควรถูกตัดออก)</div>
      {paras}
      <div class="outbrain-widget">ข่าวแนะนำจากผู้สนับสนุน (ควรตัดออก)</div>
    </article>
  </main>
  <footer>สงวนลิขสิทธิ์ DoodDown Training Lab</footer>
</body>
</html>"""
    )


@router.get("/properties", response_class=HTMLResponse)
def sandbox_properties(page: int = 1) -> HTMLResponse:
    per_page = 3
    start = (max(1, page) - 1) * per_page
    batch = SAMPLE_PROPERTIES[start : start + per_page]
    if not batch:
        return HTMLResponse("<h1>ไม่พบหน้าประกาศ</h1>", status_code=404)

    has_next = (start + per_page) < len(SAMPLE_PROPERTIES)
    next_link = (
        f'<a rel="next" data-pagination="next" href="/sandbox/properties?page={page + 1}">หน้าถัดไป (Page {page + 1})</a>'
        if has_next
        else ""
    )
    cards_html = "\n".join(
        f"""<div class="listing-card" data-listing-card="1" data-listing-id="{p['id']}" data-title="{p['title']}" data-price="{p['price']}" data-province="{p['province']}" data-type="{p['type']}">
          <h2><a href="/sandbox/properties/{p['id']}">{p['title']}</a></h2>
          <p class="price">ราคา {p['price']} บาท | พื้นที่ {p['area']} | จังหวัด{p['province']}</p>
        </div>"""
        for p in batch
    )
    return HTMLResponse(
        f"""<!DOCTYPE html>
<html lang="th">
<head>
  <meta charset="utf-8" />
  <title>พอร์ทัลอสังหาริมทรัพย์จำลอง (หน้า {page}) | Bestland Pattern</title>
  {f'<link rel="next" href="/sandbox/properties?page={page + 1}" />' if has_next else ''}
</head>
<body>
  <main>
    <h1>ประกาศขายอสังหาริมทรัพย์ไทย — หน้า {page}</h1>
    {cards_html}
    <div class="pagination">{next_link}</div>
  </main>
</body>
</html>"""
    )


@router.get("/properties/{prop_id}", response_class=HTMLResponse)
def sandbox_property_detail(prop_id: str) -> HTMLResponse:
    prop = next((p for p in SAMPLE_PROPERTIES if p["id"] == prop_id), None)
    if not prop:
        return HTMLResponse("<h1>404 Listing Removed</h1>", status_code=404)
    ld = json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "Product",
            "name": prop["title"],
            "description": f"{prop['type']} จังหวัด{prop['province']} ขนาด {prop['area']} ราคา {prop['price']} บาท",
            "sku": prop["id"],
        },
        ensure_ascii=False,
    )
    return HTMLResponse(
        f"""<!DOCTYPE html>
<html lang="th">
<head>
  <meta charset="utf-8" />
  <title>{prop['title']} | Bestland Lab</title>
  <meta property="og:title" content="{prop['title']}" />
  <script type="application/ld+json">{ld}</script>
</head>
<body>
  <main>
    <article>
      <h1>{prop['title']}</h1>
      <p>รหัสประกาศ: {prop['id']} | ประเภท: {prop['type']} | จังหวัด: {prop['province']}</p>
      <p>ราคาเสนอขาย: {prop['price']} บาท | ขนาดพื้นที่: {prop['area']}</p>
      <p>ทำเลศักยภาพสูง เหมาะสำหรับพัฒนาโครงการหรือถือครองลงทุนระยะยาว โฉนดครุฑแดงพร้อมโอนทันที</p>
    </article>
  </main>
</body>
</html>"""
    )


@router.get("/sec-filings", response_class=HTMLResponse)
def sandbox_sec_filings() -> HTMLResponse:
    return HTMLResponse(
        """<!DOCTYPE html>
<html lang="th">
<head>
  <meta charset="utf-8" />
  <title>แบบรายงานการเปลี่ยนแปลงการถือหลักทรัพย์ (Form 59 Lab) | Billionaire Pattern</title>
</head>
<body>
  <main>
    <h1>รายงานการซื้อขายหลักทรัพย์ของผู้บริหาร (จำลองโครงสร้าง ก.ล.ต.)</h1>
    <p>ตัวอย่างการสกัดตาราง HTML พร้อมแปลงวันที่พุทธศักราช (พ.ศ.) เป็น ISO-8601 (ค.ศ.) อัตโนมัติ</p>
    <table class="sec-table" border="1">
      <thead>
        <tr>
          <th>บริษัท (Symbol)</th>
          <th>ชื่อผู้รายงาน</th>
          <th>ประเภทหลักทรัพย์</th>
          <th>วันที่ทำรายการ</th>
          <th>จำนวนหุ้น</th>
          <th>ราคาเฉลี่ย (บาท)</th>
          <th>วิธีการได้มา/จำหน่าย</th>
        </tr>
      </thead>
      <tbody>
        <tr><td>บมจ. แอดวานซ์ อินโฟร์ เซอร์วิส (ADVANC)</td><td>นาย สมชาย วิสัยทัศน์</td><td>หุ้นสามัญ</td><td>01/12/2569</td><td>50,000</td><td>286.50</td><td>ซื้อ</td></tr>
        <tr><td>บมจ. ปตท. (PTT)</td><td>นางสาว วรรณา พลังงาน</td><td>หุ้นสามัญ</td><td>02/12/2569</td><td>120,000</td><td>34.25</td><td>ซื้อ</td></tr>
        <tr><td>บมจ. ซีพี ออลล์ (CPALL)</td><td>นาย ธนากร ค้าปลีก</td><td>หุ้นสามัญ</td><td>02/12/2569</td><td>80,000</td><td>64.75</td><td>ขาย</td></tr>
        <tr><td>บมจ. เดลต้า อีเลคโทรนิคส์ (DELTA)</td><td>นาย วิศวะ นวัตกรรม</td><td>หุ้นสามัญ</td><td>03/12/2569</td><td>15,000</td><td>142.00</td><td>ซื้อ</td></tr>
      </tbody>
    </table>
  </main>
</body>
</html>"""
    )


@router.get("/rate-limited", response_class=HTMLResponse)
def sandbox_rate_limited(request: Request, item: int = 1) -> HTMLResponse:
    """Enforces strict per-exit-IP quota: max 2 requests per 10s per Exit IP!

    Without Proxy -> all requests share 'Direct-Office-IP' -> request #3+ immediately hits HTTP 429!
    With Proxy Pool -> rotates across 6 Exit IPs -> up to 12 requests sail through with HTTP 200!
    """
    exit_ip = request.headers.get("X-DoodDown-Exit-IP") or "Direct-Office-IP (110.168.1.99)"
    exit_label = request.headers.get("X-DoodDown-Exit-Node") or exit_ip
    now = time.monotonic()
    window_s = 10.0
    max_per_window = 2

    with _STATE_LOCK:
        _SANDBOX_STATS["rate_limit_requests"] += 1
        _SANDBOX_STATS["exit_ip_counts"][exit_ip] = _SANDBOX_STATS["exit_ip_counts"].get(exit_ip, 0) + 1
        ts_list = [t for t in _IP_WINDOWS.get(exit_ip, []) if (now - t) < window_s]
        if len(ts_list) >= max_per_window:
            _IP_WINDOWS[exit_ip] = ts_list
            _SANDBOX_STATS["rate_limit_429"] += 1
            return HTMLResponse(
                f"<h1>429 Too Many Requests</h1><p>Exit IP {exit_label} เกินโควตา 2 ครั้ง / 10 วินาที</p>",
                status_code=429,
                headers={"Retry-After": "3"},
            )
        ts_list.append(now)
        _IP_WINDOWS[exit_ip] = ts_list
        _SANDBOX_STATS["rate_limit_200"] += 1

    return HTMLResponse(
        f"""<!DOCTYPE html>
<html lang="th">
<head><meta charset="utf-8" /><title>สินค้าเรตลิมิต #{item} | Proxy Rotation Lab</title></head>
<body>
  <main>
    <article>
      <h1>ข้อมูลราคาตลาดสินค้าชุดที่ #{item}</h1>
      <p>ดึงข้อมูลสำเร็จผ่าน IP ปลายทาง: <strong>{exit_label}</strong></p>
      <p>เซิร์ฟเวอร์นี้จำกัดโควตาสูงสุดเพียง 2 คำขอต่อ 10 วินาทีต่อ 1 IP หากยิงตรงจาก IP เดียวจะถูกตอบกลับ HTTP 429 ทันที แต่เมื่อเปิดใช้ Dynamic Proxy Pool ระบบจะกระจายคำขอออกหลาย IP อย่างสมดุล</p>
    </article>
  </main>
</body>
</html>"""
    )


@router.get("/flaky", response_class=HTMLResponse)
def sandbox_flaky(item: int = 1) -> HTMLResponse:
    """Fails the first attempt with HTTP 503, succeeds on the 2nd attempt (Worker Retry Demo)."""
    key = f"item-{item}"
    with _STATE_LOCK:
        seen = _FLAKY_SEEN.get(key, 0) + 1
        _FLAKY_SEEN[key] = seen

    if seen == 1:
        return HTMLResponse(
            f"<h1>503 Service Temporarily Unavailable</h1><p>จำลองเซิร์ฟเวอร์ต้นทางสะดุดชั่วคราวสำหรับรายการ #{item}</p>",
            status_code=503,
        )

    return HTMLResponse(
        f"""<!DOCTYPE html>
<html lang="th">
<head><meta charset="utf-8" /><title>กู้คืนสำเร็จ #{item} | Worker Retry Lab</title></head>
<body>
  <main>
    <article>
      <h1>รายการ #{item} — กู้คืนสำเร็จหลัง Retry (ครั้งที่ {seen})</h1>
      <p>หากใช้สคริปต์ธรรมดาที่ไม่มี Durable Queue และ Exponential Backoff งานนี้จะพังทันที แต่ Crawler Worker แยกประเภท HTTP 503 เป็น Transient Error แล้วหน่วงเวลาดึงใหม่อัตโนมัติจนสำเร็จ</p>
    </article>
  </main>
</body>
</html>"""
    )


@router.get("/waf-gate", response_class=HTMLResponse)
def sandbox_waf_gate() -> HTMLResponse:
    """Simulates a Cloudflare Turnstile anti-bot challenge (honest blocked detection demo)."""
    return HTMLResponse(
        """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Just a moment... | Attention Required</title>
</head>
<body>
  <h1>Checking your browser before accessing this website</h1>
  <div class="cf-turnstile" data-sitekey="demo-turnstile-lab"></div>
  <p>DoodDown Policy: Anti-bot challenges are detected honestly and marked as 'blocked' without bypass.</p>
</body>
</html>""",
        status_code=403,
    )


@router.get("/private-admin", response_class=HTMLResponse)
def sandbox_private_admin() -> HTMLResponse:
    return HTMLResponse(
        "<h1>Private Admin Area</h1><p>หน้านี้ถูกห้ามไว้ใน /sandbox/robots.txt เพื่อทดสอบ RFC 9309 RobotsGate</p>"
    )


@router.get("/tor-check", response_class=HTMLResponse)
def sandbox_tor_check(request: Request, item: int = 1) -> HTMLResponse:
    """Simulates a target server inspected via a 3-Hop TOR Onion Circuit.

    Demonstrates:
    - Origin IP is completely hidden behind Guard -> Middle -> Exit hops
    - Noticeably higher multi-hop latency compared to Direct/Datacenter Proxy
    - Public TOR Exit Node Blocklist (flagged exit returns HTTP 403 honestly marked 'blocked')
    """
    circuit = request.headers.get("X-DoodDown-Tor-Circuit") or "Direct-Office-IP (ไม่ผ่าน TOR)"
    exit_ip = request.headers.get("X-DoodDown-Tor-Exit-IP") or "110.168.1.99"
    flagged = request.headers.get("X-DoodDown-Tor-Flagged", "false").lower() == "true"
    hop_delay_ms = int(request.headers.get("X-DoodDown-Tor-Delay-Ms") or "0")

    if hop_delay_ms > 0:
        time.sleep(min(hop_delay_ms, 800) / 1000.0)

    if flagged:
        return HTMLResponse(
            f"""<!DOCTYPE html>
<html lang="th">
<head><meta charset="utf-8" /><title>Access Denied — TOR Exit Node Blocked</title></head>
<body>
  <h1>403 Forbidden — Cloudflare WAF / TOR Exit Node Blocklist</h1>
  <p>Exit IP <strong>{exit_ip}</strong> อยู่ในรายชื่อสาธารณะของ TOR Exit Nodes — เว็บปลายทางจึงปฏิเสธหรือบังคับ CAPTCHA</p>
  <p>Circuit: {circuit} | แนวทางที่ถูกต้อง: บันทึก blocked อย่างซื่อสัตย์ หรือหมุน Circuit ใหม่ (SIGNAL NEWNYM) / พิจารณา Residential Proxy</p>
</body>
</html>""",
            status_code=403,
        )

    is_tor = "->" in circuit or "→" in circuit or circuit.startswith("TOR:")
    privacy_note = (
        "ปกปิด Origin IP สำเร็จ! เว็บปลายทางเห็นเฉพาะ Exit Node ไม่ทราบ IP ออฟฟิศ (110.168.1.99)"
        if is_tor
        else "คำเตือน: ยิงตรงไม่ผ่าน TOR — เว็บปลายทางมองเห็น IP จริงขององค์กรทันที"
    )
    return HTMLResponse(
        f"""<!DOCTYPE html>
<html lang="th">
<head><meta charset="utf-8" /><title>TOR Onion Circuit Check #{item} | Anonymity Lab</title></head>
<body>
  <main>
    <article>
      <h1>ผลตรวจสอบเส้นทาง TOR Onion Routing ชุดที่ #{item}</h1>
      <p>เส้นทาง 3-Hop Circuit: <strong>{circuit}</strong> | Exit IP ที่ปลายทางเห็น: <strong>{exit_ip}</strong></p>
      <p>{privacy_note}</p>
      <p>สังเกตค่า Latency (ms) ในตาราง Job Queue: การวิ่งข้าม 3 โหนดทั่วโลก (Guard → Middle → Exit) ใช้เวลามากกว่า Direct/Proxy ปกติ แต่แลกมาด้วยความเป็นส่วนตัวสูงสุดระดับ Unlinkable Anonymity</p>
    </article>
  </main>
</body>
</html>"""
    )


@router.get("/tor-onion-intel", response_class=HTMLResponse)
def sandbox_tor_onion_intel(request: Request, item: int = 1) -> HTMLResponse:
    """Simulates a .onion / Threat Intelligence hidden service reachable ONLY through TOR (socks5h://)."""
    circuit = request.headers.get("X-DoodDown-Tor-Circuit") or ""
    exit_ip = request.headers.get("X-DoodDown-Tor-Exit-IP") or "110.168.1.99"
    hop_delay_ms = int(request.headers.get("X-DoodDown-Tor-Delay-Ms") or "0")

    if not circuit:
        return HTMLResponse(
            """<!DOCTYPE html>
<html lang="th">
<head><meta charset="utf-8" /><title>403 TOR Network Required (.onion Hidden Service)</title></head>
<body>
  <h1>403 Access Denied — จำเป็นต้องเชื่อมต่อผ่านเครือข่าย TOR (socks5h://127.0.0.1:9050)</h1>
  <p>แหล่งข้อมูล Threat Intelligence / .onion Hidden Service ไม่สามารถเข้าถึงผ่านอินเทอร์เน็ตปกติ (Direct IP) ได้ และต้องใช้ Remote DNS (socks5h) เพื่อป้องกัน DNS Leak</p>
</body>
</html>""",
            status_code=403,
        )

    if hop_delay_ms > 0:
        time.sleep(min(hop_delay_ms, 800) / 1000.0)

    return HTMLResponse(
        f"""<!DOCTYPE html>
<html lang="th">
<head><meta charset="utf-8" /><title>OSINT Threat Feed (.onion Lab) #{item}</title></head>
<body>
  <main>
    <article>
      <h1>[OSINT / Threat Intel #{item}] รายงานเฝ้าระวัง Credential Leak บน .onion Sandbox</h1>
      <p>เชื่อมต่อสำเร็จผ่าน TOR Onion Service | Circuit: <strong>{circuit}</strong> | Exit: <strong>{exit_ip}</strong></p>
      <p>ตัวอย่างข้อมูลเฝ้าระวังสำหรับทีม SOC / Cyber Threat Intelligence: พบการแจ้งเตือนโดเมนปลอม phishing-example[.]invalid ควรแจ้งทีม Security ตรวจสอบและป้องกัน (ห้ามเก็บข้อมูลส่วนบุคคล/PII)</p>
    </article>
  </main>
</body>
</html>"""
    )
