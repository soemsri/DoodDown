"""Security-hardened HTTP Client & Browser Subrequest Guard.

Consolidated from:
- Billionaire `http_client.py`: SSRF defense (IPv4/IPv6/IPv4-mapped/metadata), manual redirect hop checks,
  10 MB response cap, incremental gzip/deflate decompression bomb defense (50:1), httpcore SOCKS5 timeout guard.
- NewsSweeper `browser_fetcher.py`: BrowserSubrequestGuard blocking images/fonts/media/ws & private networks.
"""

from __future__ import annotations

import ipaddress
import socket
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

import httpx

DEFAULT_MAX_RESPONSE_BYTES: int = 10 * 1024 * 1024  # 10 MB
DEFAULT_MAX_REDIRECTS: int = 5
DEFAULT_TIMEOUT_SECONDS: float = 12.0
MAX_DECOMPRESSION_RATIO: float = 50.0


def install_httpcore_socks_timeout_guard() -> None:
    """Prevent httpcore 1.0.x SOCKS5 handshake from resetting socket timeout to None (infinite stall).

    Production lesson from Billionaire (`http_client.py`): flaky SOCKS5 proxies can accept TCP
    and hang forever during auth/CONNECT negotiation if `timeout` is not enforced.
    """
    try:
        from httpcore._backends.sync import SyncStream
    except Exception:
        return

    if getattr(SyncStream, "_dooddown_timeout_guarded", False):
        return

    orig_read = SyncStream.read
    orig_write = SyncStream.write

    def _guarded_read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        if timeout is None:
            sock_timeout = self._sock.gettimeout()
            timeout = sock_timeout if (sock_timeout is not None and sock_timeout > 0) else 5.0
        return orig_read(self, max_bytes, timeout=timeout)

    def _guarded_write(self, buffer: bytes, timeout: float | None = None) -> None:
        if timeout is None:
            sock_timeout = self._sock.gettimeout()
            timeout = sock_timeout if (sock_timeout is not None and sock_timeout > 0) else 5.0
        return orig_write(self, buffer, timeout=timeout)

    SyncStream.read = _guarded_read  # type: ignore[method-assign]
    SyncStream.write = _guarded_write  # type: ignore[method-assign]
    SyncStream._dooddown_timeout_guarded = True  # type: ignore[attr-defined]


install_httpcore_socks_timeout_guard()


FORBIDDEN_IPV4_NETWORKS: list[ipaddress.IPv4Network] = [
    ipaddress.IPv4Network("0.0.0.0/8"),
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("100.64.0.0/10"),
    ipaddress.IPv4Network("127.0.0.0/8"),
    ipaddress.IPv4Network("169.254.0.0/16"),  # Cloud metadata (AWS/GCP/Azure)
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.0.0.0/24"),
    ipaddress.IPv4Network("192.0.2.0/24"),
    ipaddress.IPv4Network("192.88.99.0/24"),
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("198.18.0.0/15"),
    ipaddress.IPv4Network("198.51.100.0/24"),
    ipaddress.IPv4Network("203.0.113.0/24"),
    ipaddress.IPv4Network("224.0.0.0/4"),
    ipaddress.IPv4Network("240.0.0.0/4"),
    ipaddress.IPv4Network("255.255.255.255/32"),
]

FORBIDDEN_IPV6_NETWORKS: list[ipaddress.IPv6Network] = [
    ipaddress.IPv6Network("::/128"),
    ipaddress.IPv6Network("::1/128"),
    ipaddress.IPv6Network("100::/64"),
    ipaddress.IPv6Network("2001:db8::/32"),
    ipaddress.IPv6Network("fc00::/7"),
    ipaddress.IPv6Network("fe80::/10"),
    ipaddress.IPv6Network("ff00::/8"),
]

FORBIDDEN_HOSTNAMES: set[str] = {
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata.internal",
    "instance-data",
}

BLOCKED_BROWSER_RESOURCES: set[str] = {
    "image",
    "media",
    "font",
    "imageset",
    "websocket",
    "eventsource",
}

FORBIDDEN_SCHEMES: set[str] = {
    "data",
    "blob",
    "file",
    "javascript",
    "chrome",
    "chrome-extension",
    "about",
}


class SSRFError(ValueError):
    """Raised when a URL targets a forbidden scheme, internal IP, or cloud metadata host."""


class ResponseTooLargeError(ValueError):
    """Raised when an HTTP response exceeds the byte size cap."""


class DecompressionBombError(ValueError):
    """Raised when compressed data expands past the safe ratio."""


class SafeHttpRedirectError(ValueError):
    """Raised on redirect loops or excessive redirects."""


@dataclass(frozen=True)
class SafeHttpResponse:
    status_code: int
    headers: dict[str, str]
    content: bytes
    url: str
    elapsed_ms: float
    history: list[str] = field(default_factory=list)
    proxy_used: str | None = None

    @property
    def text(self) -> str:
        encoding = "utf-8"
        content_type = self.headers.get("content-type", "")
        if "charset=" in content_type.lower():
            parts = content_type.lower().split("charset=", 1)
            if len(parts) > 1:
                encoding = parts[1].split(";")[0].strip().strip('"').strip("'")
        try:
            return self.content.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            return self.content.decode("utf-8", errors="replace")


def is_ip_allowed(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True only if the IP is publicly routable and outside all forbidden SSRF ranges."""

    def _is_safe(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
        return not (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_reserved
            or addr.is_multicast
        )

    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_ip_allowed(ip.ipv4_mapped)
        for net_v6 in FORBIDDEN_IPV6_NETWORKS:
            if ip in net_v6:
                return False
        return _is_safe(ip)

    for net_v4 in FORBIDDEN_IPV4_NETWORKS:
        if ip in net_v4:
            return False
    return _is_safe(ip)


def resolve_hostname(
    hostname: str, port: int = 80
) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    try:
        return [ipaddress.ip_address(hostname)]
    except ValueError:
        pass

    results: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    try:
        addrinfo = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SSRFError(f"Cannot resolve hostname {hostname!r}: {exc}") from exc

    for item in addrinfo:
        ip_str = item[4][0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
            if ip_obj not in results:
                results.append(ip_obj)
        except ValueError:
            continue

    if not results:
        raise SSRFError(f"No IP addresses resolved for hostname {hostname!r}")
    return results


def is_allowed_sandbox_url(url: str, sandbox_origin: str | None) -> bool:
    """Allow ONLY explicitly scoped `/sandbox/...` URLs on the local classroom lab server."""
    if not sandbox_origin:
        return False
    u = urlsplit(url)
    s = urlsplit(sandbox_origin)
    return (
        u.scheme == s.scheme
        and (u.hostname or "").lower() == (s.hostname or "").lower()
        and (u.port or (443 if u.scheme == "https" else 80))
        == (s.port or (443 if s.scheme == "https" else 80))
        and (u.path.startswith("/sandbox/") or u.path == "/sandbox")
    )


def validate_url_ssrf(
    url: str,
    *,
    resolve_dns: bool = True,
    sandbox_origin: str | None = None,
) -> tuple[str, list[str]]:
    """Validate URL scheme and destination IPs against SSRF attacks."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise SSRFError(f"Forbidden URL scheme {parts.scheme!r}; only http/https allowed")

    if is_allowed_sandbox_url(url, sandbox_origin):
        return url, ["127.0.0.1"]

    hostname = parts.hostname
    if not hostname:
        raise SSRFError("URL hostname must not be empty")

    lower_host = hostname.lower().strip(".")
    if lower_host in FORBIDDEN_HOSTNAMES:
        raise SSRFError(f"Forbidden internal/metadata host {hostname!r}")

    resolved_ips: list[str] = []
    if resolve_dns:
        port = parts.port or (443 if parts.scheme == "https" else 80)
        ips = resolve_hostname(lower_host, port)
        for ip in ips:
            if not is_ip_allowed(ip):
                raise SSRFError(f"SSRF blocked: forbidden destination IP {ip} for host {hostname!r}")
            resolved_ips.append(str(ip))

    return url, resolved_ips


class SafeHttpClient:
    """Hardened HTTP client with SSRF check on every redirect hop, size caps, and gzip bomb guard."""

    def __init__(
        self,
        *,
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
        max_redirects: int = DEFAULT_MAX_REDIRECTS,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        user_agent: str = "DoodDownBot/1.0 (+https://dooddown.internal)",
        proxy_url: str | None = None,
        sandbox_origin: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.max_response_bytes = max_response_bytes
        self.max_redirects = max_redirects
        self.timeout_seconds = timeout_seconds
        self.user_agent = user_agent
        self.proxy_url = proxy_url
        self.sandbox_origin = sandbox_origin
        self.transport = transport

    def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        proxy_url: str | None = None,
        timeout_seconds: float | None = None,
        max_response_bytes: int | None = None,
        url_guard: Callable[[str], None] | None = None,
    ) -> SafeHttpResponse:
        effective_proxy = proxy_url if proxy_url is not None else self.proxy_url
        # Local sandbox traffic uses virtual proxy headers instead of external proxy tunnels
        if is_allowed_sandbox_url(url, self.sandbox_origin):
            effective_proxy = None

        current_url = url
        limit_bytes = max_response_bytes or self.max_response_bytes
        timeout = timeout_seconds or self.timeout_seconds
        req_headers = {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "th-TH,th;q=0.9,en-US;q=0.8,en;q=0.7",
            "Accept-Encoding": "gzip, deflate",
        }
        if headers:
            req_headers.update(headers)

        history: list[str] = []
        visited: set[str] = set()
        t0 = time.perf_counter()

        client_kwargs: dict[str, object] = {
            "timeout": httpx.Timeout(timeout, connect=min(5.0, timeout)),
            "follow_redirects": False,
        }
        if effective_proxy:
            client_kwargs["proxy"] = effective_proxy
        if self.transport is not None:
            client_kwargs["transport"] = self.transport

        with httpx.Client(**client_kwargs) as client:  # type: ignore[arg-type]
            for redirect_count in range(self.max_redirects + 1):
                if current_url in visited:
                    raise SafeHttpRedirectError(f"Redirect loop detected at {current_url}")
                visited.add(current_url)

                if url_guard is not None:
                    url_guard(current_url)

                # SSRF check before EVERY hop (initial + every redirect!)
                validate_url_ssrf(
                    current_url,
                    resolve_dns=(self.transport is None),
                    sandbox_origin=self.sandbox_origin,
                )
                history.append(current_url)

                req = client.build_request("GET", current_url, headers=req_headers)
                resp = client.send(req, stream=True)

                content_length_str = resp.headers.get("content-length")
                if content_length_str is not None:
                    try:
                        cl = int(content_length_str)
                        if cl > limit_bytes:
                            resp.close()
                            raise ResponseTooLargeError(
                                f"Content-Length {cl} exceeds {limit_bytes} byte limit"
                            )
                    except ValueError:
                        pass

                if resp.is_redirect and "location" in resp.headers:
                    if redirect_count >= self.max_redirects:
                        resp.close()
                        raise SafeHttpRedirectError(
                            f"Max redirects ({self.max_redirects}) exceeded for {url}"
                        )
                    next_url = urljoin(current_url, resp.headers["location"])
                    resp.close()
                    current_url = next_url
                    continue

                encoding = resp.headers.get("content-encoding", "").lower()
                try:
                    if encoding in ("gzip", "deflate"):
                        body = self._read_compressed_stream(resp, limit_bytes)
                    else:
                        buf = bytearray()
                        for chunk in resp.iter_bytes(chunk_size=16384):
                            if len(buf) + len(chunk) > limit_bytes:
                                raise ResponseTooLargeError(
                                    f"Response body exceeded {limit_bytes} byte limit"
                                )
                            buf.extend(chunk)
                        body = bytes(buf)
                finally:
                    resp.close()

                elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return SafeHttpResponse(
                    status_code=resp.status_code,
                    headers=resp_headers,
                    content=body,
                    url=current_url,
                    elapsed_ms=elapsed_ms,
                    history=history,
                    proxy_used=effective_proxy,
                )

        raise SafeHttpRedirectError("Too many redirects")

    @staticmethod
    def _read_compressed_stream(resp: httpx.Response, limit_bytes: int) -> bytes:
        """Incrementally decompress gzip/deflate while defending against decompression bombs."""
        encoding = resp.headers.get("content-encoding", "").lower()
        wbits = 16 + zlib.MAX_WBITS if "gzip" in encoding else zlib.MAX_WBITS
        decompressor = zlib.decompressobj(wbits)
        decompressed = bytearray()
        compressed_count = 0

        for chunk in resp.iter_raw(chunk_size=16384):
            compressed_count += len(chunk)
            decompressed.extend(decompressor.decompress(chunk))
            if len(decompressed) > limit_bytes:
                raise ResponseTooLargeError(
                    f"Decompressed size {len(decompressed)} exceeded {limit_bytes} bytes"
                )
            if len(decompressed) > 65536 and compressed_count > 0:
                ratio = len(decompressed) / compressed_count
                if ratio > MAX_DECOMPRESSION_RATIO:
                    raise DecompressionBombError(
                        f"Decompression bomb detected: ratio {ratio:.1f}:1 > {MAX_DECOMPRESSION_RATIO}:1"
                    )

        decompressed.extend(decompressor.flush())
        if len(decompressed) > limit_bytes:
            raise ResponseTooLargeError(
                f"Decompressed size {len(decompressed)} exceeded {limit_bytes} bytes"
            )
        return bytes(decompressed)


class BrowserSubrequestGuard:
    """Subrequest filter for headless browsers (from NewsSweeper `browser_fetcher.py`).

    Blocks bandwidth-heavy assets (images, media, fonts, websockets) and enforces SSRF protection
    on every subrequest a JavaScript page attempts to fire.
    """

    def __init__(self, *, disallow_private_network: bool = True) -> None:
        self.disallow_private_network = disallow_private_network
        self.blocked_count = 0

    def check_subrequest(self, url: str, resource_type: str) -> tuple[bool, str | None]:
        if resource_type.lower() in BLOCKED_BROWSER_RESOURCES:
            self.blocked_count += 1
            return False, f"blocked_resource_type:{resource_type.lower()}"

        parsed = urlsplit(url)
        scheme = parsed.scheme.lower()
        if scheme in FORBIDDEN_SCHEMES or scheme not in ("http", "https"):
            self.blocked_count += 1
            return False, f"forbidden_scheme:{scheme}"

        if self.disallow_private_network:
            try:
                validate_url_ssrf(url, resolve_dns=True)
            except SSRFError as exc:
                self.blocked_count += 1
                return False, f"ssrf_blocked:{exc}"

        return True, None
