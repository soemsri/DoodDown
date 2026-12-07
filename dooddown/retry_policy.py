"""Smart Error Classification & Jittered Backoff Engine.

Harvested from:
- NewsSweeper `retry_policy.py`: ErrorCategory taxonomy, Retry-After parser (int & HTTP-date), jittered backoff.
- Bestland `run-crawler-worker.mjs`: Honest `blocked` classification for 401/403/CAPTCHA without retry or bypass.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from enum import StrEnum

import httpx

from dooddown.security import DecompressionBombError, ResponseTooLargeError, SSRFError


class ErrorCategory(StrEnum):
    TRANSIENT = "transient"
    RATE_LIMIT = "rate_limit"
    BLOCKED = "blocked"
    AUTH_FAILURE = "auth_failure"
    NOT_FOUND = "not_found"
    PERMANENT = "permanent"


@dataclass(frozen=True)
class ClassifiedError:
    category: ErrorCategory
    status_code: int | None
    retryable: bool
    retry_after_seconds: int | None
    reason: str
    is_content_deleted: bool = False


def parse_retry_after(header_value: str | None) -> int | None:
    """Parse HTTP Retry-After header (delta-seconds or RFC 7231 HTTP-date)."""
    if not header_value:
        return None
    cleaned = header_value.strip()
    try:
        return max(1, min(3600, int(cleaned)))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        diff = int((dt - datetime.now(UTC)).total_seconds())
        return max(1, min(3600, diff))
    except Exception:
        return None


def classify_http_status(
    status_code: int,
    headers: dict[str, str] | None = None,
    anti_bot_signals: list[str] | None = None,
) -> ClassifiedError:
    """Classify HTTP status + anti-bot signals into retryable or terminal categories."""
    hdr = {k.lower(): v for k, v in (headers or {}).items()}
    retry_after = parse_retry_after(hdr.get("retry-after"))

    if anti_bot_signals:
        sig_str = ", ".join(anti_bot_signals[:4])
        return ClassifiedError(
            category=ErrorCategory.BLOCKED,
            status_code=status_code,
            retryable=False,
            retry_after_seconds=None,
            reason=f"Anti-bot / access gate detected ({sig_str}) — recorded honestly without bypass",
        )

    if status_code in (401, 403):
        return ClassifiedError(
            category=ErrorCategory.BLOCKED if status_code == 403 else ErrorCategory.AUTH_FAILURE,
            status_code=status_code,
            retryable=False,
            retry_after_seconds=None,
            reason=f"HTTP {status_code} Access Denied / Authorization Required — stopped without retry",
        )

    if status_code == 429:
        suffix = f" (Retry-After: {retry_after}s)" if retry_after else ""
        return ClassifiedError(
            category=ErrorCategory.RATE_LIMIT,
            status_code=429,
            retryable=True,
            retry_after_seconds=retry_after,
            reason=f"HTTP 429 Too Many Requests{suffix} — applying backpressure & proxy rotation",
        )

    if status_code in (404, 410):
        return ClassifiedError(
            category=ErrorCategory.NOT_FOUND,
            status_code=status_code,
            retryable=False,
            retry_after_seconds=None,
            reason=f"HTTP {status_code} Resource Not Found / Gone",
            is_content_deleted=(status_code == 410),
        )

    if status_code in (408, 425, 500, 502, 503, 504):
        return ClassifiedError(
            category=ErrorCategory.TRANSIENT,
            status_code=status_code,
            retryable=True,
            retry_after_seconds=retry_after,
            reason=f"HTTP {status_code} Transient Upstream Error — eligible for exponential backoff retry",
        )

    return ClassifiedError(
        category=ErrorCategory.PERMANENT,
        status_code=status_code,
        retryable=False,
        retry_after_seconds=None,
        reason=f"HTTP {status_code} Permanent Client/Protocol Error",
    )


def classify_exception(exc: Exception) -> ClassifiedError:
    if isinstance(exc, httpx.HTTPStatusError):
        return classify_http_status(exc.response.status_code, dict(exc.response.headers))
    if isinstance(exc, (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError, OSError)):
        return ClassifiedError(
            category=ErrorCategory.TRANSIENT,
            status_code=None,
            retryable=True,
            retry_after_seconds=None,
            reason=f"Transient network/timeout error: {type(exc).__name__}: {exc}",
        )
    if isinstance(exc, SSRFError):
        return ClassifiedError(
            category=ErrorCategory.PERMANENT,
            status_code=None,
            retryable=False,
            retry_after_seconds=None,
            reason=f"Security policy violation (SSRF blocked): {exc}",
        )
    if isinstance(exc, (ResponseTooLargeError, DecompressionBombError)):
        return ClassifiedError(
            category=ErrorCategory.PERMANENT,
            status_code=None,
            retryable=False,
            retry_after_seconds=None,
            reason=f"Payload safety violation: {exc}",
        )
    return ClassifiedError(
        category=ErrorCategory.PERMANENT,
        status_code=None,
        retryable=False,
        retry_after_seconds=None,
        reason=f"Unhandled error ({type(exc).__name__}): {exc}",
    )


def calculate_retry_delay(
    attempt_count: int,
    classified: ClassifiedError,
    *,
    base_delay_s: float = 1.5,
    max_delay_s: float = 60.0,
    with_jitter: bool = True,
) -> float:
    """Compute retry delay respecting Retry-After + jittered exponential backoff."""
    exp = max(0, attempt_count - 1)
    if classified.category == ErrorCategory.RATE_LIMIT:
        if classified.retry_after_seconds and classified.retry_after_seconds > 0:
            delay = min(max_delay_s, float(classified.retry_after_seconds))
            if with_jitter:
                delay += random.uniform(0.2, min(2.0, delay * 0.2))
            return round(delay, 2)
        delay = min(max_delay_s, max(4.0, base_delay_s * 3.0) * (2**exp))
    else:
        delay = min(max_delay_s, base_delay_s * (2**exp))

    if with_jitter:
        delay += random.uniform(0.0, delay * 0.3)
    return round(delay, 2)
