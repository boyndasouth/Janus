"""crawl: pure helpers + an end-to-end crawl of the fixtures/site mini-site (needs Chromium)."""

from __future__ import annotations

import httpx
import pytest
from playwright.async_api import Browser

from janus.core.config import Settings
from janus.models.crawl import RobotsRules
from janus.tools.crawl import (
    _origin,  # pyright: ignore[reportPrivateUsage]
    _select,  # pyright: ignore[reportPrivateUsage]
    _site_origins,  # pyright: ignore[reportPrivateUsage]
    crawl,
    group_patterns,
    normalize_url,
    parse_sitemap,
    registrable_domain,
)


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("www.example.com", "example.com"),
        ("a.b.example.co.uk", "example.co.uk"),
        ("www.city.gov.uk", "city.gov.uk"),
        ("alice.github.io", "alice.github.io"),  # private suffix: not shared with bob.github.io
        ("127.0.0.1", "127.0.0.1"),
        ("localhost", "localhost"),
    ],
)
def test_registrable_domain(host: str, expected: str) -> None:
    assert registrable_domain(host) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("HTTPS://Example.com:443/a#frag", "https://example.com/a"),
        ("http://example.com", "http://example.com/"),
        ("https://example.com/p?utm_source=x&id=3&fbclid=y", "https://example.com/p?id=3"),
        ("https://example.com:8443/p", "https://example.com:8443/p"),
        ("mailto:a@example.com", None),
        ("javascript:void(0)", None),
        ("tel:+15550100", None),
        ("https://example.com/index.html", "https://example.com/"),
        ("https://example.com/docs/INDEX.HTM?lang=en", "https://example.com/docs/?lang=en"),
        ("https://example.com/index.html.bak", "https://example.com/index.html.bak"),
        ("https://example.com/myindex.html", "https://example.com/myindex.html"),
    ],
)
def test_normalize_url(raw: str, expected: str | None) -> None:
    assert normalize_url(raw) == expected


def test_group_patterns() -> None:
    urls = [
        "https://x.test/",
        "https://x.test/about",
        "https://x.test/contact",
        "https://x.test/blog/first-post",
        "https://x.test/blog/second-post",
        "https://x.test/item/123",
        "https://x.test/item/456/reviews",
        "https://x.test/docs/intro",
    ]
    patterns = group_patterns(urls)
    assert patterns["https://x.test/about"] == "/about"  # depth-1 pages are not collapsed
    assert patterns["https://x.test/contact"] == "/contact"
    assert patterns["https://x.test/blog/first-post"] == "/blog/{*}"
    assert patterns["https://x.test/blog/second-post"] == "/blog/{*}"
    assert patterns["https://x.test/item/123"] == "/item/{id}"
    assert patterns["https://x.test/item/456/reviews"] == "/item/{id}/reviews"
    assert patterns["https://x.test/docs/intro"] == "/docs/intro"  # only child: kept


def test_parse_sitemap_urlset_index_and_garbage() -> None:
    urlset = (
        b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        b"<url><loc>https://x.test/a</loc></url><url><loc> /b </loc></url></urlset>"
    )
    assert parse_sitemap(urlset, "https://x.test/sitemap.xml") == (
        ["https://x.test/a", "https://x.test/b"],
        [],
    )
    index = (
        b'<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        b"<sitemap><loc>https://x.test/s1.xml</loc></sitemap></sitemapindex>"
    )
    assert parse_sitemap(index, "https://x.test/") == ([], ["https://x.test/s1.xml"])
    assert parse_sitemap(b"<not xml", "https://x.test/") == ([], [])


def test_parse_sitemap_rejects_entity_expansion() -> None:
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaaaaaaaa">'
        b'<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;"><!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">'
        b'<!ENTITY d "&c;&c;&c;&c;&c;&c;&c;&c;&c;&c;"><!ENTITY e "&d;&d;&d;&d;&d;&d;&d;&d;&d;&d;">'
        b'<!ENTITY f "&e;&e;&e;&e;&e;&e;&e;&e;&e;&e;"><!ENTITY g "&f;&f;&f;&f;&f;&f;&f;&f;&f;&f;">'
        b'<!ENTITY h "&g;&g;&g;&g;&g;&g;&g;&g;&g;&g;">]>'
        b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>&h;</loc></url>'
        b"</urlset>"
    )
    # expat's amplification limit makes this a ParseError -> treated as an empty sitemap.
    assert parse_sitemap(bomb, "https://x.test/") == ([], [])


@pytest.mark.browser
async def test_crawl_mini_site(
    browser: Browser, site_base_url: str, tool_settings: Settings
) -> None:
    result = await crawl(
        f"{site_base_url}/", page_budget=5, browser=browser, settings=tool_settings
    )
    base = site_base_url
    assert result.registrable_domain == "127.0.0.1"
    assert result.robots.status == "ok"

    selected = [(c.url.removeprefix(base), c.pattern) for c in result.selected]
    assert selected == [
        ("/", "/"),
        ("/about.html", "/about.html"),
        ("/blog/a.html", "/blog/{*}"),
        ("/contact.html", "/contact.html"),  # only discoverable via the sitemap
    ], "start + one page per template, capped by available templates"

    sources = {c.url.removeprefix(base): c.source for c in result.candidates}
    assert sources["/contact.html"] == "sitemap"
    assert sources["/blog/d.html"] == "sitemap"
    assert sources["/about.html"] == "link"

    reasons = {s.url.removeprefix(base): s.reason for s in result.skipped}
    assert reasons["/private/secret.html"] == "robots"
    assert reasons["/private/hidden.html"] == "robots"
    assert reasons["/report.pdf"] == "non_html"
    assert reasons["https://other.example.org/x"] == "off_domain"
    assert reasons["/about.html"] == "duplicate"  # #team and ?utm_source variants collapse
    assert not any("mailto:" in s.url for s in result.skipped)


def _rules(*disallow: str, status: str = "ok") -> RobotsRules:
    return RobotsRules.model_validate(
        {
            "robots_url": "unused",
            "status": status,
            "rules": [{"allow": False, "pattern": p} for p in disallow],
            "sitemaps": [],
        }
    )


async def _public(host: str, port: int) -> list[str]:
    return ["93.184.215.14"]


@pytest.mark.parametrize(
    ("url", "origin"),
    [
        ("https://Shop.Example.com/a?b=1", "https://shop.example.com"),
        ("https://example.com:443/", "https://example.com"),
        ("http://example.com:80/x", "http://example.com"),
        ("http://example.com:8080/x", "http://example.com:8080"),
    ],
)
def test_origin(url: str, origin: str) -> None:
    assert _origin(url) == origin


def test_site_origins_in_discovery_order_same_site_html_only() -> None:
    discovered = [
        ("https://www.example.com/a", "link"),
        ("https://shop.example.com/cart", "link"),
        ("https://other.org/x", "link"),  # another site
        ("https://files.example.com/doc.pdf", "link"),  # not a page
        ("http://www.example.com/b", "sitemap"),  # another scheme is another origin
        ("https://shop.example.com/c", "sitemap"),
        ("mailto:a@example.com", "link"),
    ]
    assert _site_origins(discovered, "https://www.example.com/") == [
        "https://www.example.com",
        "https://shop.example.com",
        "http://www.example.com",
    ]


async def test_select_checks_each_url_against_its_own_hosts_robots(
    tool_settings: Settings,
) -> None:
    start = _rules("/private/")
    result = await _select(
        start_url="https://www.example.com/",
        final_url="https://www.example.com/",
        robots=start,
        robots_by_origin={
            "https://www.example.com": start,
            "https://shop.example.com": _rules("/"),  # blocks everything
            "https://blog.example.com": _rules("/drafts/"),
        },
        discovered=[
            ("https://www.example.com/private/x", "link"),
            ("https://www.example.com/about", "link"),
            ("https://shop.example.com/private-is-fine-here", "link"),
            ("https://blog.example.com/drafts/1", "link"),
            ("https://blog.example.com/private/ok", "link"),  # www's rule does not apply
            ("https://news.example.com/today", "link"),  # past the cap: never read
        ],
        page_budget=5,
        settings=tool_settings,
        resolver=_public,
    )
    reasons = {s.url: s.reason for s in result.skipped}
    assert reasons == {
        "https://www.example.com/private/x": "robots",
        "https://shop.example.com/private-is-fine-here": "robots",
        "https://blog.example.com/drafts/1": "robots",
        "https://news.example.com/today": "robots_unchecked",
    }
    assert [c.url for c in result.candidates] == [
        "https://www.example.com/",
        "https://www.example.com/about",
        "https://blog.example.com/private/ok",
    ]


def _recording_client(paths: list[str]) -> httpx.AsyncClient:
    async def record(request: httpx.Request) -> None:
        paths.append(request.url.raw_path.decode())

    return httpx.AsyncClient(event_hooks={"request": [record]})


@pytest.mark.browser
@pytest.mark.parametrize(
    ("start", "requested"),
    [
        ("/private/secret.html", ["/robots.txt"]),
        # the redirect hop is allowed and requested; its disallowed target never is
        (
            "/__redirect?to=/private/secret.html",
            ["/robots.txt", "/__redirect?to=/private/secret.html"],
        ),
    ],
)
async def test_crawl_reads_robots_before_loading_a_disallowed_start(
    browser: Browser, site_base_url: str, tool_settings: Settings, start: str, requested: list[str]
) -> None:
    paths: list[str] = []
    async with _recording_client(paths) as client:
        result = await crawl(
            f"{site_base_url}{start}",
            page_budget=5,
            browser=browser,
            settings=tool_settings,
            client=client,
        )
    assert paths == requested, "robots.txt first, once; the disallowed page is never requested"
    assert result.selected == []
    assert result.candidates == []
    assert [(s.url.removeprefix(site_base_url), s.reason) for s in result.skipped] == [
        ("/private/secret.html", "robots")
    ]
    assert result.robots.status == "ok"


@pytest.mark.browser
async def test_crawl_reads_robots_once_before_the_start_page(
    browser: Browser, site_base_url: str, tool_settings: Settings
) -> None:
    paths: list[str] = []
    async with _recording_client(paths) as client:
        await crawl(
            f"{site_base_url}/",
            page_budget=2,
            browser=browser,
            settings=tool_settings,
            client=client,
        )
    assert paths[:2] == ["/robots.txt", "/"]
    assert paths.count("/robots.txt") == 1


@pytest.mark.browser
async def test_crawl_respects_page_budget(
    browser: Browser, site_base_url: str, tool_settings: Settings
) -> None:
    result = await crawl(
        f"{site_base_url}/", page_budget=2, browser=browser, settings=tool_settings
    )
    assert [c.url.removeprefix(site_base_url) for c in result.selected] == ["/", "/about.html"]
