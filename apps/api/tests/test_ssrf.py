"""SSRF validation tests. No network: a fake resolver and httpx.MockTransport stand in."""

from __future__ import annotations

import ipaddress
import socket

import httpx
import pytest

from janus.core.config import Settings
from janus.core.ssrf import (
    UrlRejectedError,
    is_blocked_ip,
    safe_get,
    system_resolver,
    validate_url,
)
from janus.models.ssrf import ValidatedUrl

PUBLIC_IP = "93.184.215.14"

DNS: dict[str, list[str]] = {
    "example.com": [PUBLIC_IP],
    "www.example.com": [PUBLIC_IP],
    "xn--bcher-kva.example": [PUBLIC_IP],
    "metadata.google.internal": ["169.254.169.254"],
    "localhost": ["127.0.0.1", "::1"],
    "mixed.example": [PUBLIC_IP, "10.0.0.5"],
    "internal.example": ["192.168.1.10"],
    "v6only.example": ["2606:4700:4700::1111"],
    "fixtures": ["172.18.0.3"],
}


async def fake_resolver(host: str, port: int) -> list[str]:
    """Behaves like glibc for IP literals (incl. legacy decimal/octal/hex forms), else uses DNS."""
    try:
        return [str(ipaddress.ip_address(host))]
    except ValueError:
        pass
    try:
        return [socket.inet_ntoa(socket.inet_aton(host))]
    except OSError:
        pass
    if host in DNS:
        return DNS[host]
    raise socket.gaierror(f"unknown host {host}")


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None, ssrf_dev_allow_hosts=[], ssrf_allowed_ports=[80, 443])  # pyright: ignore[reportCallIssue]


@pytest.mark.parametrize(
    ("url", "code"),
    [
        ("", "invalid_url"),
        ("ftp://example.com/", "scheme_not_allowed"),
        ("file:///etc/passwd", "scheme_not_allowed"),
        ("javascript:alert(1)", "scheme_not_allowed"),
        ("gopher://example.com/", "scheme_not_allowed"),
        ("http://user:pass@example.com/", "credentials_not_allowed"),
        ("http://example.com@127.0.0.1/", "credentials_not_allowed"),
        ("http://example.com:8080/", "port_not_allowed"),
        ("https://example.com:22/", "port_not_allowed"),
        ("http://example.com:99999/", "invalid_url"),
        ("http:///nohost", "invalid_url"),
        ("http://example.com\\@127.0.0.1/", "invalid_url"),
        ("http://exa mple.com/", "invalid_url"),
        ("http://example.com/\r\nHost: evil", "invalid_url"),
        ("http://127.0.0.1/", "blocked_ip"),
        ("http://127.1/", "blocked_ip"),
        ("http://2130706433/", "blocked_ip"),
        ("http://0x7f000001/", "blocked_ip"),
        ("http://0177.0.0.1/", "blocked_ip"),
        ("http://0.0.0.0/", "blocked_ip"),
        ("http://10.1.2.3/", "blocked_ip"),
        ("http://172.16.5.4/", "blocked_ip"),
        ("http://172.31.255.255/", "blocked_ip"),
        ("http://192.168.0.1/", "blocked_ip"),
        ("http://169.254.169.254/latest/meta-data/", "blocked_ip"),
        ("http://100.64.0.1/", "blocked_ip"),
        ("http://224.0.0.1/", "blocked_ip"),
        ("http://[::1]/", "blocked_ip"),
        ("http://[fc00::1]/", "blocked_ip"),
        ("http://[fe80::1]/", "blocked_ip"),
        ("http://[::ffff:127.0.0.1]/", "blocked_ip"),
        ("http://[::ffff:169.254.169.254]/", "blocked_ip"),
        ("http://[2002:7f00:1::]/", "blocked_ip"),
        ("http://localhost/", "blocked_ip"),
        ("http://LOCALHOST./", "blocked_ip"),
        ("http://metadata.google.internal/", "blocked_ip"),
        ("http://mixed.example/", "blocked_ip"),
        ("http://internal.example/", "blocked_ip"),
        ("http://fixtures:8080/", "port_not_allowed"),
        ("http://fixtures/", "blocked_ip"),
        ("http://does-not-exist.example/", "dns_failed"),
    ],
)
async def test_rejects_unsafe_urls(url: str, code: str, settings: Settings) -> None:
    with pytest.raises(UrlRejectedError) as excinfo:
        await validate_url(url, settings=settings, resolver=fake_resolver)
    assert excinfo.value.code == code


@pytest.mark.parametrize(
    ("url", "normalized"),
    [
        ("https://example.com", "https://example.com/"),
        ("HTTPS://Example.COM./About?q=1#frag", "https://example.com/About?q=1"),
        ("http://example.com:80/x", "http://example.com/x"),
        ("https://example.com:443/", "https://example.com/"),
        ("http://Bücher.example/", "http://xn--bcher-kva.example/"),
        ("https://v6only.example/", "https://v6only.example/"),
        (f"http://{PUBLIC_IP}/", f"http://{PUBLIC_IP}/"),
    ],
)
async def test_accepts_and_normalizes_public_urls(
    url: str, normalized: str, settings: Settings
) -> None:
    result = await validate_url(url, settings=settings, resolver=fake_resolver)
    assert result.url == normalized
    assert result.resolved_ips
    assert result.dev_allowed is False


async def test_dev_allowlist_skips_port_and_ip_checks() -> None:
    dev = Settings(_env_file=None, ssrf_dev_allow_hosts=["fixtures"])  # pyright: ignore[reportCallIssue]
    result = await validate_url("http://fixtures:8080/a.html", settings=dev, resolver=fake_resolver)
    assert result.dev_allowed is True
    assert result.url == "http://fixtures:8080/a.html"
    # The allowlist is exact-match: other private hosts stay blocked.
    with pytest.raises(UrlRejectedError):
        await validate_url("http://internal.example/", settings=dev, resolver=fake_resolver)


@pytest.mark.parametrize("literal", ["2130706433", "0x7f.1", "127.1", "[::ffff:7f00:1]"])
async def test_real_resolver_numeric_forms_are_blocked(literal: str, settings: Settings) -> None:
    # getaddrinfo on numeric hosts does not touch the network.
    with pytest.raises(UrlRejectedError) as excinfo:
        await validate_url(f"http://{literal}/", settings=settings, resolver=system_resolver)
    assert excinfo.value.code == "blocked_ip"


@pytest.mark.parametrize(
    ("ip", "blocked"),
    [
        ("8.8.8.8", False),
        ("2606:4700:4700::1111", False),
        ("127.0.0.1", True),
        ("::", True),
        ("2001:db8::1", True),
        ("2001:0:4136:e378:8000:63bf:3fff:fdd2", True),  # Teredo (2001::/32) is not global
        ("2002:0808:0808::1", True),  # all 6to4 (2002::/16) is non-global: conservative
        ("not-an-ip", True),
    ],
)
def test_is_blocked_ip(ip: str, blocked: bool) -> None:
    assert is_blocked_ip(ip) is blocked


def _client(routes: dict[str, httpx.Response]) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        return routes.get(str(request.url), httpx.Response(404))

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_safe_get_follows_and_validates_redirects(settings: Settings) -> None:
    routes = {
        "http://example.com/": httpx.Response(
            301, headers={"location": "https://www.example.com/"}
        ),
        "https://www.example.com/": httpx.Response(302, headers={"location": "/home"}),
        "https://www.example.com/home": httpx.Response(
            200, headers={"content-type": "text/html"}, content=b"<html>ok</html>"
        ),
    }
    async with _client(routes) as client:
        result = await safe_get(
            "http://example.com/", client=client, settings=settings, resolver=fake_resolver
        )
    assert result.status_code == 200
    assert result.final.url == "https://www.example.com/home"
    assert [h.url for h in result.hops] == [
        "http://example.com/",
        "https://www.example.com/",
        "https://www.example.com/home",
    ]
    assert result.body == b"<html>ok</html>"


@pytest.mark.parametrize(
    "location",
    [
        "http://169.254.169.254/latest/meta-data/",
        "http://localhost/admin",
        "http://[::1]/",
        "http://example.com:8080/",
        "file:///etc/passwd",
    ],
)
async def test_safe_get_rejects_redirect_to_blocked_target(
    location: str, settings: Settings
) -> None:
    routes = {"https://example.com/": httpx.Response(302, headers={"location": location})}
    async with _client(routes) as client:
        with pytest.raises(UrlRejectedError):
            await safe_get(
                "https://example.com/", client=client, settings=settings, resolver=fake_resolver
            )


async def test_safe_get_check_hop_runs_before_each_request(settings: Settings) -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://www.example.com/blocked"})

    checked: list[str] = []

    async def check_hop(hop: ValidatedUrl) -> None:
        checked.append(hop.url)
        if "blocked" in hop.url:
            raise RuntimeError("stop")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(RuntimeError):
            await safe_get(
                "https://example.com/",
                client=client,
                settings=settings,
                resolver=fake_resolver,
                check_hop=check_hop,
            )
    assert checked == ["https://example.com/", "https://www.example.com/blocked"]
    assert requested == ["https://example.com/"], "the stopped hop is never requested"


async def test_safe_get_redirect_loop_is_capped(settings: Settings) -> None:
    routes = {"https://example.com/": httpx.Response(302, headers={"location": "/"})}
    async with _client(routes) as client:
        with pytest.raises(UrlRejectedError) as excinfo:
            await safe_get(
                "https://example.com/", client=client, settings=settings, resolver=fake_resolver
            )
    assert excinfo.value.code == "too_many_redirects"


async def test_safe_get_enforces_size_limit(settings: Settings) -> None:
    routes = {"https://example.com/": httpx.Response(200, content=b"x" * 2048)}
    async with _client(routes) as client:
        with pytest.raises(UrlRejectedError) as excinfo:
            await safe_get(
                "https://example.com/",
                client=client,
                settings=settings,
                resolver=fake_resolver,
                max_bytes=1024,
            )
    assert excinfo.value.code == "response_too_large"
