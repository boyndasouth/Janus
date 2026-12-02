"""crawl: pure helpers + an end-to-end crawl of the fixtures/site mini-site (needs Chromium)."""

from __future__ import annotations

import pytest
from playwright.async_api import Browser

from curbcut.core.config import Settings
from curbcut.tools.crawl import (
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


@pytest.mark.browser
async def test_crawl_respects_page_budget(
    browser: Browser, site_base_url: str, tool_settings: Settings
) -> None:
    result = await crawl(
        f"{site_base_url}/", page_budget=2, browser=browser, settings=tool_settings
    )
    assert [c.url.removeprefix(site_base_url) for c in result.selected] == ["/", "/about.html"]
