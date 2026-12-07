"""Unified Multi-Layer Extraction, Discovery & Anti-Bot Detection Pipeline.

Consolidated from:
- NewsSweeper `website_discovery.py`: XXE-safe RSS 2.0, Atom 1.0, and XML Sitemap parsers.
- NewsSweeper `article_extractor.py`: JSON-LD + OpenGraph + Semantic DOM extraction with ad/nav/paywall filtering.
- Bestland `thai-portals-parsers.ts`: Anti-bot signal detection (honest reporting, zero CAPTCHA bypass) & pagination next-link discovery.
- Billionaire / TradingAgents `sec_scraper.py`: HTML Table parser + Thai Buddhist Era (พ.ศ. ↔ ค.ศ.) date normalization.
- VirtualOffice / Bestland: SHA-256 Content Fingerprinting for deduplication.
"""

from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup


class XXESecurityError(ValueError):
    """Raised when an XML feed/sitemap contains forbidden DOCTYPE or ENTITY declarations."""


ANTI_BOT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("cloudflare_turnstile", re.compile(r"cf-turnstile|challenges\.cloudflare\.com/turnstile", re.I)),
    ("cloudflare_challenge", re.compile(r"Just a moment\.\.\.|Checking your browser before accessing|__cf_chl_", re.I)),
    ("datadome_challenge", re.compile(r"geo\.captcha-delivery\.com|datadome", re.I)),
    ("recaptcha_gate", re.compile(r"g-recaptcha|www\.google\.com/recaptcha/api", re.I)),
    ("hcaptcha_gate", re.compile(r"h-captcha|js\.hcaptcha\.com", re.I)),
    ("access_denied_waf", re.compile(r"<title>[^<]*(Access Denied|Attention Required|403 Forbidden|Bot Verification)", re.I)),
]

NOISE_TAGS = {"script", "style", "noscript", "iframe", "svg", "nav", "footer", "header", "aside", "form"}
NOISE_CLASS_TOKENS = ("ad-", "advert", "sponsor", "outbrain", "taboola", "cookie", "banner", "sidebar", "comment", "share-buttons")
PAYWALL_TOKENS = ("paywall", "subscriber-only", "locked-content", "membership-gate")


def content_sha256(text: str) -> str:
    """Compute normalized SHA-256 fingerprint for content deduplication."""
    normalized = re.sub(r"\s+", " ", text.strip()).encode("utf-8")
    return hashlib.sha256(normalized).hexdigest()


def parse_thai_date(text: str) -> str | None:
    """Convert Thai Buddhist Era or CE 'DD/MM/YYYY' into ISO-8601 'YYYY-MM-DD' (from Billionaire/SEC)."""
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", (text or "").strip())
    if not m:
        return None
    day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if year > 2400:
        year -= 543
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def parse_datetime_hint(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return None
    cleaned = raw.strip()
    try:
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC).isoformat()
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC).isoformat()
    except Exception:
        return parse_thai_date(cleaned)


def detect_anti_bot_signals(html: str, title: str | None = None) -> list[str]:
    """Detect WAF/CAPTCHA/Turnstile gates honestly without attempting bypass (from Bestland)."""
    sample = f"<title>{title or ''}</title>\n{html[:40000]}"
    hits: list[str] = []
    for name, pattern in ANTI_BOT_PATTERNS:
        if pattern.search(sample):
            hits.append(name)
    return hits


def _check_xml_safety(xml_text: str) -> None:
    """Block XXE & Billion Laughs entity expansion attacks (from NewsSweeper)."""
    upper = xml_text[:8192].upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise XXESecurityError("XML DOCTYPE/ENTITY declarations are forbidden (XXE defense)")


@dataclass
class DiscoveredLink:
    url: str
    title: str | None = None
    published_at: str | None = None
    kind: str = "fetch"
    hint: str | None = None


def parse_rss_or_atom(xml_text: str, base_url: str | None = None) -> list[DiscoveredLink]:
    """Safely parse RSS 2.0 or Atom 1.0 feeds into DiscoveredLink items."""
    _check_xml_safety(xml_text)
    root = ET.fromstring(xml_text)
    ns = ""
    if root.tag.startswith("{"):
        ns = root.tag.split("}")[0] + "}"

    items: list[DiscoveredLink] = []
    # RSS 2.0
    channel = root.find("channel")
    if channel is not None or root.tag == "channel":
        ch = channel if channel is not None else root
        for el in ch.findall("item"):
            link = (el.findtext("link") or "").strip()
            if not link:
                continue
            if base_url:
                link = urljoin(base_url, link)
            items.append(
                DiscoveredLink(
                    url=link,
                    title=(el.findtext("title") or "").strip() or None,
                    published_at=parse_datetime_hint(el.findtext("pubDate")),
                    kind="fetch",
                    hint=(el.findtext("description") or "").strip()[:240] or None,
                )
            )
        return items

    # Atom 1.0
    for entry in root.findall(f"{ns}entry"):
        href = ""
        for link_el in entry.findall(f"{ns}link"):
            if link_el.get("rel", "alternate") == "alternate" and link_el.get("href"):
                href = link_el.get("href", "").strip()
                break
            if not href and link_el.get("href"):
                href = link_el.get("href", "").strip()
        if not href:
            continue
        if base_url:
            href = urljoin(base_url, href)
        pub = entry.findtext(f"{ns}published") or entry.findtext(f"{ns}updated")
        items.append(
            DiscoveredLink(
                url=href,
                title=(entry.findtext(f"{ns}title") or "").strip() or None,
                published_at=parse_datetime_hint(pub),
                kind="fetch",
                hint=(entry.findtext(f"{ns}summary") or "").strip()[:240] or None,
            )
        )
    return items


def parse_sitemap_xml(xml_text: str, base_url: str | None = None) -> list[DiscoveredLink]:
    """Safely parse XML Sitemap (<urlset> or <sitemapindex>)."""
    _check_xml_safety(xml_text)
    root = ET.fromstring(xml_text)
    ns = ""
    if root.tag.startswith("{"):
        ns = root.tag.split("}")[0] + "}"

    items: list[DiscoveredLink] = []
    for node in root.findall(f"{ns}url"):
        loc = (node.findtext(f"{ns}loc") or "").strip()
        if loc:
            items.append(
                DiscoveredLink(
                    url=urljoin(base_url, loc) if base_url else loc,
                    published_at=parse_datetime_hint(node.findtext(f"{ns}lastmod")),
                    kind="fetch",
                )
            )
    for node in root.findall(f"{ns}sitemap"):
        loc = (node.findtext(f"{ns}loc") or "").strip()
        if loc:
            items.append(
                DiscoveredLink(
                    url=urljoin(base_url, loc) if base_url else loc,
                    published_at=parse_datetime_hint(node.findtext(f"{ns}lastmod")),
                    kind="sitemap",
                )
            )
    return items


def _extract_json_ld(soup: BeautifulSoup) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for script in soup.find_all("script", attrs={"type": re.compile(r"application/ld\+json", re.I)}):
        raw = (script.string or script.get_text() or "").strip()
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
        except Exception:
            continue
        if isinstance(parsed, list):
            blocks.extend(x for x in parsed if isinstance(x, dict))
        elif isinstance(parsed, dict):
            if isinstance(parsed.get("@graph"), list):
                blocks.extend(x for x in parsed["@graph"] if isinstance(x, dict))
            else:
                blocks.append(parsed)
    return blocks


def _extract_meta_tags(soup: BeautifulSoup) -> dict[str, str]:
    tags: dict[str, str] = {}
    for meta in soup.find_all("meta"):
        key = (meta.get("property") or meta.get("name") or "").strip().lower()
        val = (meta.get("content") or "").strip()
        if key and val and key not in tags:
            tags[key] = val
    return tags


def extract_html_tables(soup: BeautifulSoup) -> list[dict[str, Any]]:
    """Extract structured tables with automatic Thai Buddhist Era date normalization."""
    tables: list[dict[str, Any]] = []
    for idx, table in enumerate(soup.find_all("table")):
        headers = [th.get_text(" ", strip=True) for th in table.find_all("th")]
        rows_data: list[dict[str, Any]] = []
        for tr in table.find_all("tr"):
            cells = tr.find_all("td")
            if not cells:
                continue
            vals = [c.get_text(" ", strip=True) for c in cells]
            if headers and len(headers) == len(vals):
                row_obj: dict[str, Any] = dict(zip(headers, vals))
            else:
                row_obj = {f"col_{i}": v for i, v in enumerate(vals)}
            # Auto-enrich Thai Buddhist Era dates (e.g. 09/10/2569 -> 2026-10-09)
            for k, v in list(row_obj.items()):
                iso = parse_thai_date(str(v))
                if iso and re.search(r"\d{1,2}/\d{1,2}/2[56]\d{2}", str(v)):
                    row_obj[f"{k}_iso"] = iso
            rows_data.append(row_obj)
        if rows_data:
            tables.append({"table_index": idx, "headers": headers, "row_count": len(rows_data), "rows": rows_data})
    return tables


def extract_pagination_and_cards(soup: BeautifulSoup, base_url: str) -> dict[str, Any]:
    """Extract listing cards & same-site next-page links (from Bestland pagination engine)."""
    base_host = (urlsplit(base_url).hostname or "").lower()
    next_url: str | None = None

    # Check <link rel="next"> or <a rel="next"> or data-next-page
    next_el = soup.find("link", rel=lambda r: r and "next" in r) or soup.find(
        "a", rel=lambda r: r and "next" in r
    )
    if not next_el:
        next_el = soup.find("a", attrs={"data-pagination": "next"})
    if next_el and next_el.get("href"):
        candidate = urljoin(base_url, str(next_el["href"]).strip())
        if (urlsplit(candidate).hostname or "").lower() == base_host:
            next_url = candidate

    detail_links: list[dict[str, str]] = []
    seen: set[str] = set()
    for card in soup.select("[data-listing-card], article a[href], .listing-card a[href]"):
        link_el = card if card.name == "a" else card.find("a", href=True)
        if not link_el or not link_el.get("href"):
            continue
        href = urljoin(base_url, str(link_el["href"]).strip())
        if (urlsplit(href).hostname or "").lower() != base_host:
            continue
        if href in seen or href == base_url:
            continue
        seen.add(href)
        detail_links.append(
            {
                "url": href,
                "title": link_el.get_text(" ", strip=True)[:160] or card.get_text(" ", strip=True)[:160],
            }
        )

    return {"next_url": next_url, "detail_links": detail_links}


@dataclass
class ExtractedDocument:
    url: str
    record_type: str
    title: str
    author: str | None
    published_at: str | None
    summary: str
    full_text: str
    structured: dict[str, Any] = field(default_factory=dict)
    links: list[str] = field(default_factory=list)
    discovered_items: list[DiscoveredLink] = field(default_factory=list)
    next_page_url: str | None = None
    content_hash: str = ""
    completeness: str = "full"
    warnings: list[str] = field(default_factory=list)


def extract_html_document(
    html: str,
    url: str,
    *,
    css_selector: str | None = None,
    record_type: str = "article",
) -> ExtractedDocument:
    """Multi-layer HTML extraction: JSON-LD + OpenGraph + Semantic DOM + Tables + Custom CSS."""
    soup = BeautifulSoup(html, "lxml")
    warnings: list[str] = []

    json_ld = _extract_json_ld(soup)
    meta = _extract_meta_tags(soup)
    tables = extract_html_tables(soup)
    pag = extract_pagination_and_cards(soup, url)

    # Extract custom CSS selector matches if requested
    custom_matches: list[str] = []
    if css_selector:
        try:
            custom_matches = [
                el.get_text(" ", strip=True)
                for el in soup.select(css_selector)
                if el.get_text(" ", strip=True)
            ]
        except Exception as exc:
            warnings.append(f"invalid_css_selector:{exc}")

    # Title resolution priority: JSON-LD headline -> og:title -> <h1> -> <title>
    ld_primary = next(
        (
            b
            for b in json_ld
            if any(
                t in str(b.get("@type", "")).lower()
                for t in ("article", "newsarticle", "blogposting", "product", "realestate")
            )
        ),
        json_ld[0] if json_ld else {},
    )
    h1_el = soup.find("h1")
    title_el = soup.find("title")
    title = (
        str(ld_primary.get("headline") or ld_primary.get("name") or "").strip()
        or meta.get("og:title", "")
        or (h1_el.get_text(" ", strip=True) if h1_el else "")
        or (title_el.get_text(" ", strip=True) if title_el else "")
        or url
    )

    # Author
    raw_author = ld_primary.get("author")
    author: str | None = None
    if isinstance(raw_author, dict):
        author = str(raw_author.get("name", "")).strip() or None
    elif isinstance(raw_author, list) and raw_author:
        first = raw_author[0]
        author = str(first.get("name", "") if isinstance(first, dict) else first).strip() or None
    elif isinstance(raw_author, str):
        author = raw_author.strip() or None
    if not author:
        author = meta.get("author") or meta.get("article:author")

    # Published date
    published_at = parse_datetime_hint(
        str(ld_primary.get("datePublished") or "")
        or meta.get("article:published_time")
        or meta.get("pubdate")
    )

    # Summary
    summary = (
        str(ld_primary.get("description") or "").strip()
        or meta.get("og:description", "")
        or meta.get("description", "")
    )

    # Collect outbound links before cleaning noise
    base_host = (urlsplit(url).hostname or "").lower()
    same_site_links: list[str] = []
    seen_links: set[str] = set()
    for a in soup.find_all("a", href=True):
        full = urljoin(url, str(a["href"]).strip())
        if full.startswith(("http://", "https://")) and full not in seen_links:
            seen_links.add(full)
            if (urlsplit(full).hostname or "").lower() == base_host:
                same_site_links.append(full)
            if len(same_site_links) >= 50:
                break

    # Clean noise tags & detect paywalls
    is_paywall = False
    for el in list(soup.find_all(True)):
        if getattr(el, "attrs", None) is None:
            continue
        classes = " ".join(el.get("class") or []).lower()
        el_id = str(el.get("id") or "").lower()
        if any(pw in classes or pw in el_id for pw in PAYWALL_TOKENS):
            is_paywall = True
            el.decompose()
            continue
        if el.name in NOISE_TAGS or any(tok in classes or tok in el_id for tok in NOISE_CLASS_TOKENS):
            el.decompose()

    # Semantic body extraction
    main_container = soup.find("article") or soup.find("main") or soup.body or soup
    paragraphs = [
        p.get_text(" ", strip=True)
        for p in main_container.find_all(["p", "li", "h2", "h3"])
        if len(p.get_text(" ", strip=True)) >= 12
    ]
    full_text = "\n\n".join(paragraphs)
    if not full_text:
        full_text = main_container.get_text(" ", strip=True)[:8000]

    if not summary and full_text:
        summary = full_text[:240]

    completeness = "full"
    if is_paywall:
        completeness = "partial"
        warnings.append("paywall_marker_detected")
    elif len(full_text.strip()) < 40 and not tables and not custom_matches:
        completeness = "empty"
        warnings.append("possible_spa_unrendered_shell")

    # Extract structured listing fields if present (data-* attributes like FazWaz/Bestland)
    cards: list[dict[str, Any]] = []
    for card in soup.select("[data-listing-card]"):
        cards.append(
            {
                "id": card.get("data-listing-id", ""),
                "title": card.get("data-title", "") or card.get_text(" ", strip=True)[:120],
                "price_thb": card.get("data-price", ""),
                "province": card.get("data-province", ""),
                "property_type": card.get("data-type", ""),
            }
        )

    structured: dict[str, Any] = {
        "json_ld_count": len(json_ld),
        "json_ld": json_ld[:3],
        "open_graph": {k: v for k, v in meta.items() if k.startswith("og:")},
        "tables": tables,
        "cards": cards,
        "custom_selector": css_selector,
        "custom_matches": custom_matches[:100],
    }

    if tables and record_type == "article":
        record_type = "table"
    elif cards and record_type == "article":
        record_type = "listing"

    discovered = [
        DiscoveredLink(url=item["url"], title=item["title"], kind="fetch")
        for item in pag["detail_links"]
    ]

    fingerprint_input = f"{title}\n{full_text}\n{json.dumps(tables, ensure_ascii=False, sort_keys=True)}"
    return ExtractedDocument(
        url=url,
        record_type=record_type,
        title=title[:300],
        author=author,
        published_at=published_at,
        summary=summary[:500],
        full_text=full_text[:25000],
        structured=structured,
        links=same_site_links,
        discovered_items=discovered,
        next_page_url=pag["next_url"],
        content_hash=content_sha256(fingerprint_input),
        completeness=completeness,
        warnings=warnings,
    )
