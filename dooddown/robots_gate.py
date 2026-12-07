"""RFC 9309 robots.txt Compliance Engine (harvested from ThailandData `watchdata_core/robots.py`).

Supports:
- Longest-match precedence & Allow tie-breaking
- Wildcard `*` and end-anchor `$`
- Preserved query strings (e.g. `Disallow: /?`)
- Exact product-token matching + wildcard `*` fallback
- In-memory TTL cache per origin
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit

from dooddown.security import SafeHttpClient

ROBOTS_TTL_SECONDS = 3600 * 6


def robots_status_for_http(status_code: int) -> str:
    """RFC 9309 §2.3.1: 2xx parse, 4xx unavailable (allow), 5xx unreachable (disallow)."""
    if 200 <= status_code < 300:
        return "ok"
    if 400 <= status_code < 500:
        return "unavailable"
    return "unreachable"


def _normalize_target(url: str) -> str:
    parts = urlsplit(url)
    path = quote(unquote(parts.path or "/"), safe="/:@!$&'()*+,;=-._~")
    if not path.startswith("/"):
        path = "/" + path
    if parts.query:
        query = quote(unquote(parts.query), safe="/?:@!$&'()*+,;=-._~=")
        return f"{path}?{query}"
    raw_after_host = url.split(parts.netloc, 1)[-1] if parts.netloc else url
    if raw_after_host.split("#", 1)[0].endswith("?"):
        return f"{path}?"
    return path


def _normalize_pattern(raw_pattern: str) -> str:
    end_anchor = raw_pattern.endswith("$")
    core = raw_pattern[:-1] if end_anchor else raw_pattern
    pieces = [quote(unquote(seg), safe="/?:@!$&'()+,;=-._~=") for seg in core.split("*")]
    rebuilt = "*".join(pieces)
    return f"{rebuilt}$" if end_anchor else rebuilt


def _compile_pattern(pattern: str) -> re.Pattern[str]:
    end_anchor = pattern.endswith("$")
    core = pattern[:-1] if end_anchor else pattern
    regex = ".*".join(re.escape(seg) for seg in core.split("*"))
    if end_anchor:
        regex += r"\Z"
    return re.compile(regex)


def parse_robots_groups(robots_txt: str) -> tuple[dict[str, list[tuple[str, bool]]], float | None]:
    """Parse robots.txt groups and optional Crawl-delay."""
    text = robots_txt.lstrip("\ufeff")
    groups: dict[str, list[tuple[str, bool]]] = {}
    current_agents: list[str] = []
    seen_non_ua = False
    crawl_delay: float | None = None

    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        field, value = line.split(":", 1)
        key = field.strip().lower()
        val = value.strip()
        if key == "user-agent":
            if seen_non_ua:
                current_agents = []
                seen_non_ua = False
            agent = val.split("/", 1)[0].strip().lower()
            if agent:
                current_agents.append(agent)
                groups.setdefault(agent, [])
        elif key in ("allow", "disallow"):
            if not current_agents:
                continue
            seen_non_ua = True
            if key == "disallow" and not val:
                continue
            if not val:
                continue
            norm = _normalize_pattern(val)
            is_allow = key == "allow"
            for agent in current_agents:
                groups.setdefault(agent, []).append((norm, is_allow))
        elif key == "crawl-delay" and current_agents:
            seen_non_ua = True
            try:
                crawl_delay = max(0.0, float(val))
            except ValueError:
                pass
    return groups, crawl_delay


def is_url_allowed(
    status: str | None,
    robots_txt: str | None,
    product_token: str,
    url: str,
) -> tuple[bool, str]:
    """Evaluate RFC 9309 robots rules and return (allowed, reason)."""
    if status == "unavailable":
        return True, "robots.txt 4xx unavailable (RFC 9309 default allow)"
    if status != "ok" or robots_txt is None:
        return False, "robots.txt unreachable (RFC 9309 default disallow)"
    parts = urlsplit(url)
    if parts.path == "/robots.txt":
        return True, "robots.txt itself is always allowed"

    groups, _ = parse_robots_groups(robots_txt)
    if not groups:
        return True, "no rules defined"

    token = product_token.split("/", 1)[0].strip().lower()
    matched_agents = [
        agent
        for agent in groups
        if agent != "*" and (token == agent or token.startswith(agent + "-"))
    ]
    if matched_agents:
        max_len = max(len(a) for a in matched_agents)
        rules = [
            rule
            for agent in matched_agents
            if len(agent) == max_len
            for rule in groups[agent]
        ]
    elif "*" in groups:
        rules = groups["*"]
    else:
        return True, "no matching User-agent group"

    target = _normalize_target(url)
    best: tuple[int, bool, str] | None = None
    for pattern, is_allow in rules:
        if _compile_pattern(pattern).match(target):
            candidate = (len(pattern.encode("utf-8")), is_allow, pattern)
            if best is None or (candidate[0], candidate[1]) > (best[0], best[1]):
                best = candidate

    if best is None:
        return True, "no matching disallow rule"
    return best[1], f"matched {'Allow' if best[1] else 'Disallow'}: {best[2]}"


@dataclass
class _CachedRobots:
    status: str
    content: str | None
    crawl_delay: float | None
    fetched_at: float


class RobotsGate:
    """Cached RFC 9309 robots.txt gate for crawler workers."""

    def __init__(self, product_token: str = "DoodDownBot", sandbox_origin: str | None = None) -> None:
        self.product_token = product_token
        self.sandbox_origin = sandbox_origin
        self._cache: dict[str, _CachedRobots] = {}
        self._lock = threading.Lock()

    def check(self, url: str, policy: str = "enforce") -> tuple[bool, str, float | None]:
        """Return (allowed, reason, crawl_delay)."""
        if policy == "ignore":
            return True, "robots_policy=ignore", None

        parts = urlsplit(url)
        if not parts.scheme or not parts.netloc:
            return True, "invalid_origin", None

        # Use /sandbox/robots.txt for classroom sandbox lab
        if parts.path.startswith("/sandbox/"):
            robots_url = f"{parts.scheme}://{parts.netloc}/sandbox/robots.txt"
            cache_key = f"{parts.scheme}://{parts.netloc}/sandbox"
            eval_url = url.replace("/sandbox/", "/", 1)
        else:
            robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
            cache_key = f"{parts.scheme}://{parts.netloc}"
            eval_url = url

        now = time.time()
        cached: _CachedRobots | None = None
        with self._lock:
            entry = self._cache.get(cache_key)
            if entry and (now - entry.fetched_at) < ROBOTS_TTL_SECONDS:
                cached = entry

        if cached is None:
            client = SafeHttpClient(
                timeout_seconds=4.0,
                max_response_bytes=512 * 1024,
                sandbox_origin=self.sandbox_origin,
            )
            try:
                resp = client.get(robots_url)
                status = robots_status_for_http(resp.status_code)
                content = resp.text if status == "ok" else None
                _, delay = parse_robots_groups(content) if content else ({}, None)
            except Exception:
                status, content, delay = "unavailable", None, None

            cached = _CachedRobots(
                status=status,
                content=content,
                crawl_delay=delay,
                fetched_at=now,
            )
            with self._lock:
                self._cache[cache_key] = cached

        allowed, reason = is_url_allowed(cached.status, cached.content, self.product_token, eval_url)
        if not allowed and policy == "advisory":
            return True, f"advisory_warning ({reason})", cached.crawl_delay
        return allowed, reason, cached.crawl_delay
