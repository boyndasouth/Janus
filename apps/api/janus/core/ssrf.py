"""SSRF defenses (SPEC §10).

- Only http/https, only allowed ports, no userinfo, no parser-differential characters.
- Every resolved IP must be globally routable (rejects private, loopback, link-local/metadata,
  CGNAT, multicast, reserved, ULA, and IPv4-mapped/6to4/Teredo forms of those).
- Redirects are followed manually and every hop is re-validated.

Residual risk (documented in docs/DECISIONS.md): DNS rebinding between this check and the
HTTP client's / browser's own resolution.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from janus.core.config import Settings
from janus.models.ssrf import RejectCode, SafeResponse, ValidatedUrl

Resolver = Callable[[str, int], Awaitable[list[str]]]
HopCheck = Callable[[ValidatedUrl], Awaitable[None]]

_DEFAULT_PORTS = {"http": 80, "https": 443}
_REDIRECT_CODES = {301, 302, 303, 307, 308}
# Characters that browsers and Python's URL parser treat differently, or that should never appear.
_FORBIDDEN_CHARS = set("\\\t\r\n ") | {chr(c) for c in range(0x20)}


class UrlRejectedError(Exception):
    """A URL failed SSRF validation. Maps to the API error shape {error: {code, message}}."""

    def __init__(self, code: RejectCode, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code: RejectCode = code
        self.message = message


async def system_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]).split("%", 1)[0] for info in infos})


def is_blocked_ip(raw: str) -> bool:
    """True if the address is not safe to connect to from a public crawler."""
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return True
    if isinstance(ip, ipaddress.IPv6Address):
        embedded = ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)
        if embedded is not None and is_blocked_ip(str(embedded)):
            return True
    return not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_unspecified


def _normalize_host(hostname: str) -> str:
    host = hostname.rstrip(".").lower()
    try:
        host.encode("ascii")
    except UnicodeEncodeError:
        try:
            host = host.encode("idna").decode("ascii")
        except UnicodeError as exc:
            raise UrlRejectedError("invalid_url", "Host name is not valid.") from exc
    return host


async def validate_url(
    url: str,
    *,
    settings: Settings,
    resolver: Resolver = system_resolver,
) -> ValidatedUrl:
    """Parse, normalize and validate a URL; resolve its host and reject unsafe destinations."""
    if not url or any(ch in _FORBIDDEN_CHARS for ch in url):
        raise UrlRejectedError("invalid_url", "URL is empty or contains forbidden characters.")
    try:
        parts = urlsplit(url.strip())
        explicit_port = parts.port
    except ValueError as exc:
        raise UrlRejectedError("invalid_url", "URL could not be parsed.") from exc

    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS:
        raise UrlRejectedError("scheme_not_allowed", "Only http and https URLs can be scanned.")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise UrlRejectedError("credentials_not_allowed", "URLs with credentials are not allowed.")
    if not parts.hostname:
        raise UrlRejectedError("invalid_url", "URL has no host.")

    host = _normalize_host(parts.hostname)
    port = explicit_port if explicit_port is not None else _DEFAULT_PORTS[scheme]
    dev_allowed = host in settings.ssrf_dev_allow_hosts

    if not dev_allowed and port not in settings.ssrf_allowed_ports:
        raise UrlRejectedError("port_not_allowed", f"Port {port} is not allowed.")

    try:
        ips = await resolver(host, port)
    except (OSError, UnicodeError) as exc:
        raise UrlRejectedError("dns_failed", f"Could not resolve host {host}.") from exc
    if not ips:
        raise UrlRejectedError("dns_failed", f"Host {host} has no addresses.")
    if not dev_allowed:
        blocked = [ip for ip in ips if is_blocked_ip(ip)]
        if blocked:
            raise UrlRejectedError("blocked_ip", f"Host {host} resolves to a non-public address.")

    netloc_host = f"[{host}]" if ":" in host else host
    netloc = netloc_host if port == _DEFAULT_PORTS[scheme] else f"{netloc_host}:{port}"
    normalized = urlunsplit((scheme, netloc, parts.path or "/", parts.query, ""))
    return ValidatedUrl(
        url=normalized,
        scheme="https" if scheme == "https" else "http",
        host=host,
        port=port,
        resolved_ips=ips,
        dev_allowed=dev_allowed,
    )


async def safe_get(
    url: str,
    *,
    client: httpx.AsyncClient,
    settings: Settings,
    resolver: Resolver = system_resolver,
    max_bytes: int | None = None,
    read_body: bool = True,
    check_hop: HopCheck | None = None,
) -> SafeResponse:
    """GET a URL, following redirects manually and validating every hop before requesting it.

    `check_hop` runs on each validated hop before it is requested; raising stops the chain
    without a request to that hop (the crawler uses it to read robots.txt first)."""
    limit = settings.crawl_max_bytes if max_bytes is None else max_bytes
    hops: list[ValidatedUrl] = []
    current = url
    for _ in range(settings.max_redirects + 1):
        validated = await validate_url(current, settings=settings, resolver=resolver)
        if check_hop is not None:
            await check_hop(validated)
        hops.append(validated)
        async with client.stream(
            "GET",
            validated.url,
            follow_redirects=False,
            headers={"User-Agent": settings.user_agent},
            timeout=settings.http_timeout_s,
        ) as response:
            location = response.headers.get("location")
            if response.status_code in _REDIRECT_CODES and location:
                current = urljoin(validated.url, location)
                continue
            body = b""
            if read_body:
                chunks: list[bytes] = []
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > limit:
                        raise UrlRejectedError(
                            "response_too_large", f"Response exceeded {limit} bytes."
                        )
                    chunks.append(chunk)
                body = b"".join(chunks)
            return SafeResponse(
                final=validated,
                hops=hops,
                status_code=response.status_code,
                content_type=response.headers.get("content-type", ""),
                body=body,
            )
    raise UrlRejectedError("too_many_redirects", f"More than {settings.max_redirects} redirects.")
