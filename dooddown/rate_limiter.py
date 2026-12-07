"""Per-Domain Rate Limiter, Operator-Group Pacing Gate & Backpressure Controller.

Consolidated from:
- NewsSweeper `rate_limiter.py`: Concurrency cap, hourly budget, min interval, exponential 429/503 backpressure.
- Bestland `run-crawler-worker.mjs`: Operator-group pacing (`delayMs + jitterMs` starting after request completes).
- Artex `egress/egress.go`: Noise profiles (`quiet`, `balanced`, `aggressive`) & global concurrency semaphore.
"""

from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from dooddown.config import NOISE_PROFILES, NoiseProfile


def extract_domain(url: str) -> str:
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "unknown").lower()
        if parsed.port and host in ("127.0.0.1", "localhost"):
            return f"{host}:{parsed.port}"
        return host
    except Exception:
        return "unknown"


@dataclass
class DomainState:
    in_flight: int = 0
    request_timestamps: list[float] = field(default_factory=list)
    next_allowed_at: float = 0.0
    backpressure_until: float = 0.0
    consecutive_429: int = 0
    total_requests: int = 0
    total_429: int = 0


class RateLimiter:
    """Thread-safe domain pacing & backpressure governor driven by active NoiseProfile."""

    def __init__(self, profile_name: str = "balanced") -> None:
        self._lock = threading.RLock()
        self._profile = NOISE_PROFILES.get(profile_name, NOISE_PROFILES["balanced"])
        self._domains: dict[str, DomainState] = {}
        self._global_in_flight = 0

    @property
    def profile(self) -> NoiseProfile:
        with self._lock:
            return self._profile

    def set_profile(self, profile_name: str) -> NoiseProfile:
        with self._lock:
            if profile_name in NOISE_PROFILES:
                self._profile = NOISE_PROFILES[profile_name]
            return self._profile

    def _state(self, domain: str) -> DomainState:
        if domain not in self._domains:
            self._domains[domain] = DomainState()
        return self._domains[domain]

    def _prune_hour(self, st: DomainState, now: float) -> None:
        cutoff = now - 3600.0
        if st.request_timestamps and st.request_timestamps[0] < cutoff:
            st.request_timestamps = [t for t in st.request_timestamps if t >= cutoff]

    def try_acquire(
        self, domain: str, *, profile_override: str | None = None
    ) -> tuple[bool, float, str]:
        """Try to reserve an execution slot for `domain`.

        Returns (granted, wait_seconds, reason).
        """
        now = time.monotonic()
        with self._lock:
            prof = (
                NOISE_PROFILES.get(profile_override, self._profile)
                if profile_override
                else self._profile
            )
            st = self._state(domain)
            self._prune_hour(st, now)

            if self._global_in_flight >= prof.max_global:
                return False, 0.25, "global_concurrency_cap"

            if st.backpressure_until > now:
                return False, round(st.backpressure_until - now, 2), "domain_backpressure_cooldown"

            if st.in_flight >= prof.max_per_host:
                return False, 0.25, "domain_concurrency_cap"

            if len(st.request_timestamps) >= prof.hourly_budget:
                return False, 10.0, "hourly_budget_exhausted"

            if st.next_allowed_at > now:
                return False, round(st.next_allowed_at - now, 2), "operator_pacing_wait"

            st.in_flight += 1
            self._global_in_flight += 1
            st.request_timestamps.append(now)
            st.total_requests += 1
            return True, 0.0, "granted"

    def release(
        self,
        domain: str,
        *,
        profile_override: str | None = None,
        extra_cooldown_s: float = 0.0,
    ) -> None:
        """Release slot and schedule next allowed time (`min_delay + random_jitter`) AFTER completion."""
        now = time.monotonic()
        with self._lock:
            prof = (
                NOISE_PROFILES.get(profile_override, self._profile)
                if profile_override
                else self._profile
            )
            st = self._state(domain)
            if st.in_flight > 0:
                st.in_flight -= 1
            if self._global_in_flight > 0:
                self._global_in_flight -= 1
            pacing_ms = prof.min_delay_ms + random.randint(0, max(0, prof.jitter_ms))
            next_at = now + (pacing_ms / 1000.0) + max(0.0, extra_cooldown_s)
            st.next_allowed_at = max(st.next_allowed_at, next_at)

    def record_backpressure(
        self, domain: str, *, retry_after_s: float | None = None
    ) -> float:
        """Record 429/503 and engage exponential backpressure window."""
        now = time.monotonic()
        with self._lock:
            st = self._state(domain)
            st.consecutive_429 += 1
            st.total_429 += 1
            if retry_after_s is not None and retry_after_s > 0:
                delay = min(120.0, float(retry_after_s))
            else:
                exp = min(st.consecutive_429 - 1, 4)
                delay = min(120.0, 3.0 * (2**exp))
            st.backpressure_until = max(st.backpressure_until, now + delay)
            return round(delay, 2)

    def record_success(self, domain: str) -> None:
        with self._lock:
            st = self._state(domain)
            st.consecutive_429 = 0

    def snapshot(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            domains = []
            for dom, st in sorted(self._domains.items()):
                self._prune_hour(st, now)
                bp_rem = max(0.0, round(st.backpressure_until - now, 1))
                domains.append(
                    {
                        "domain": dom,
                        "in_flight": st.in_flight,
                        "hourly_requests": len(st.request_timestamps),
                        "hourly_budget": self._profile.hourly_budget,
                        "total_requests": st.total_requests,
                        "total_429": st.total_429,
                        "consecutive_429": st.consecutive_429,
                        "backpressure_remaining_s": bp_rem,
                    }
                )
            return {
                "profile": self._profile.name,
                "profile_label_th": self._profile.label_th,
                "max_global": self._profile.max_global,
                "global_in_flight": self._global_in_flight,
                "domains": domains,
            }

    def reset(self) -> None:
        with self._lock:
            self._domains.clear()
            self._global_in_flight = 0
