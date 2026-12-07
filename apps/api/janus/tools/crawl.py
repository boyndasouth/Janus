"""crawl: discover candidate pages on the same site and pick a template-diverse set.

Sub-tools (each wrapped for Crew A in Milestone 2): robots_check (tools/robots.py),
fetch_sitemap, extract_links. Only the start page is rendered; sitemap + start-page links give
candidates. The Crawl Planner agent later chooses among candidates; `selected` is the
deterministic fallback.
"""

from __future__ import annotations

import asyncio
import re
import xml.etree.ElementTree as ET  # noqa: S405 (expat in 3.12 has entity-amplification limits; no external entities; size-capped)
from functools import cache
from pathlib import PurePosixPath
from typing import cast
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx
import tldextract
from playwright.async_api import Browser, Page

from janus.core.config import Settings
from janus.core.ssrf import Resolver, UrlRejectedError, safe_get, system_resolver, validate_url
from janus.models.crawl import CrawlCandidate, CrawlResult, RobotsRules, SkippedUrl
from janus.models.ssrf import ValidatedUrl
from janus.tools.browser import open_page
from janus.tools.robots import is_allowed, robots_check

_TRACKING_PARAMS = re.compile(r"^(utm_.*|fbclid|gclid|dclid|msclkid|mc_cid|mc_eid|_ga|ref)$", re.I)
_NON_HTML_EXT = frozenset(
    ".pdf .jpg .jpeg .png .gif .webp .svg .ico .zip .gz .tar .rar .7z .doc .docx .xls .xlsx "
    ".ppt .pptx .csv .mp3 .mp4 .mov .avi .webm .wav .exe .dmg .iso .xml .json .txt .css .js".split()
)
_ID_SEGMENT = re.compile(
    r"^(\d+|[0-9a-f]{8,}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$", re.I
)
_SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
_MAX_CHILD_SITEMAPS = 5


@cache
def _extractor() -> tldextract.TLDExtract:
    # Bundled Public Suffix List snapshot only (no network); private suffixes on so that
    # alice.github.io and bob.github.io are different sites.
    return tldextract.TLDExtract(
        suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True
    )


_DIR_INDEX = re.compile(r"/index\.html?$", re.IGNORECASE)


def registrable_domain(host: str) -> str:
    result = _extractor()(host)
    return result.top_domain_under_public_suffix or host.lower()


def normalize_url(url: str) -> str | None:
    """Drop fragments and tracking params, lowercase scheme/host, and fold a directory index
    (/dir/index.html -> /dir/) so the same page isn't audited twice. None if not http(s)."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if not _TRACKING_PARAMS.match(k)])
    host = parts.hostname.lower()
    default = {"http": 80, "https": 443}[parts.scheme.lower()]
    netloc = host if parts.port in (None, default) else f"{host}:{parts.port}"
    path = _DIR_INDEX.sub("/", parts.path or "/")
    return urlunsplit((parts.scheme.lower(), netloc, path, query, ""))


def url_pattern(url: str) -> str:
    """Per-URL template guess: numeric/hex/uuid segments become {id}."""
    segments = [s for s in urlsplit(url).path.split("/") if s]
    return "/" + "/".join("{id}" if _ID_SEGMENT.match(s) else s for s in segments)


def group_patterns(urls: list[str]) -> dict[str, str]:
    """URL -> pattern. Siblings below depth 1 sharing a parent collapse to parent/{*}."""
    base = {u: url_pattern(u) for u in urls}
    parents: dict[str, set[str]] = {}
    for pattern in base.values():
        segments = pattern.strip("/").split("/")
        if len(segments) >= 2:
            parents.setdefault("/".join(segments[:-1]), set()).add(segments[-1])
    out: dict[str, str] = {}
    for url, pattern in base.items():
        segments = pattern.strip("/").split("/")
        parent = "/".join(segments[:-1])
        if len(segments) >= 2 and len(parents.get(parent, set())) >= 2:
            out[url] = f"/{parent}/{{*}}"
        else:
            out[url] = pattern
    return out


def _is_non_html(url: str) -> bool:
    return PurePosixPath(urlsplit(url).path).suffix.lower() in _NON_HTML_EXT


async def extract_links(page: Page) -> list[str]:
    """Absolute hrefs from the rendered DOM (so client-rendered links are included)."""
    hrefs = await page.evaluate(
        "() => [...document.querySelectorAll('a[href], area[href]')].map((a) => a.href)"
    )
    return [str(h) for h in cast(list[object], hrefs)]


def parse_sitemap(xml_bytes: bytes, base_url: str) -> tuple[list[str], list[str]]:
    """Return (page URLs, child sitemap URLs). Relative <loc>s are resolved leniently."""
    try:
        root = ET.fromstring(xml_bytes)  # noqa: S314 (see import note)
    except ET.ParseError:
        return [], []
    locs = [
        urljoin(base_url, (el.text or "").strip())
        for el in root.iter(f"{_SITEMAP_NS}loc")
        if (el.text or "").strip()
    ]
    if root.tag == f"{_SITEMAP_NS}sitemapindex":
        return [], locs
    return locs, []


async def fetch_sitemap(
    sitemap_urls: list[str],
    *,
    client: httpx.AsyncClient,
    settings: Settings,
    resolver: Resolver = system_resolver,
) -> list[str]:
    """Fetch sitemaps (one level of sitemap-index nesting), capped by settings."""
    pages: list[str] = []
    queue = list(sitemap_urls)
    fetched = 0
    while (
        queue and fetched < 1 + _MAX_CHILD_SITEMAPS and len(pages) < settings.crawl_max_sitemap_urls
    ):
        url = queue.pop(0)
        fetched += 1
        try:
            response = await safe_get(url, client=client, settings=settings, resolver=resolver)
        except (UrlRejectedError, httpx.HTTPError):
            continue
        if response.status_code != 200:
            continue
        found, children = parse_sitemap(response.body, response.final.url)
        pages.extend(found)
        queue.extend(children)
    return pages[: settings.crawl_max_sitemap_urls]


async def crawl(
    start_url: str,
    *,
    page_budget: int,
    browser: Browser,
    settings: Settings,
    client: httpx.AsyncClient | None = None,
    resolver: Resolver = system_resolver,
) -> CrawlResult:
    owns_client = client is None
    http = client or httpx.AsyncClient()
    robots_by_origin: dict[str, RobotsRules] = {}

    async def robots_for(url: str) -> RobotsRules:
        origin = _origin(url)
        if origin not in robots_by_origin:
            robots_by_origin[origin] = await robots_check(
                url, client=http, settings=settings, resolver=resolver
            )
        return robots_by_origin[origin]

    async def check_hop(hop: ValidatedUrl) -> None:
        """robots.txt is read before the start page or any redirect target is requested."""
        rules = await robots_for(hop.url)
        if not is_allowed(rules, hop.url):
            raise _RobotsDisallowedError(hop.url, rules)

    try:
        try:
            async with open_page(
                start_url,
                browser=browser,
                settings=settings,
                resolver=resolver,
                http_client=http,
                check_hop=check_hop,
            ) as session:
                final_url = session.start.url
                links = await extract_links(session.page)
        except _RobotsDisallowedError as blocked:
            return _disallowed(start_url, blocked, page_budget)
        robots = await robots_for(final_url)
        sitemap_sources = robots.sitemaps or [urljoin(final_url, "/sitemap.xml")]
        sitemap_urls = await fetch_sitemap(
            sitemap_sources, client=http, settings=settings, resolver=resolver
        )
        discovered = [(u, "link") for u in links] + [(u, "sitemap") for u in sitemap_urls]
        # Each page follows its own host's robots.txt (RFC 9309: per scheme, host and port).
        # Other hosts on the site are read concurrently, up to CRAWL_MAX_ROBOTS_ORIGINS in all.
        room = max(0, settings.crawl_max_robots_origins - len(robots_by_origin))
        extra = [o for o in _site_origins(discovered, final_url) if o not in robots_by_origin]
        await asyncio.gather(*(robots_for(f"{o}/") for o in extra[:room]))
    finally:
        if owns_client:
            await http.aclose()

    return await _select(
        start_url=start_url,
        final_url=final_url,
        robots=robots,
        robots_by_origin=robots_by_origin,
        discovered=discovered,
        page_budget=page_budget,
        settings=settings,
        resolver=resolver,
    )


def _origin(url: str) -> str:
    """scheme://host[:port], lower-cased, default port dropped: the scope of one robots.txt."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    netloc = f"[{host}]" if ":" in host else host
    port = parts.port
    if port is not None and port != {"http": 80, "https": 443}.get(scheme):
        netloc += f":{port}"
    return f"{scheme}://{netloc}"


def _site_origins(discovered: list[tuple[str, str]], final_url: str) -> list[str]:
    """Distinct origins, in discovery order, of discovered HTML pages on the start page's site."""
    site = registrable_domain(urlsplit(final_url).hostname or "")
    origins: dict[str, None] = {}
    for raw, _ in discovered:
        url = normalize_url(raw)
        if url is None or _is_non_html(url):
            continue
        if registrable_domain(urlsplit(url).hostname or "") == site:
            origins.setdefault(_origin(url), None)
    return list(origins)


class _RobotsDisallowedError(Exception):
    def __init__(self, url: str, robots: RobotsRules) -> None:
        super().__init__(url)
        self.url = url
        self.robots = robots


def _disallowed(start_url: str, blocked: _RobotsDisallowedError, page_budget: int) -> CrawlResult:
    """The start page (or a redirect target) is disallowed: nothing was loaded, nothing is
    selected. The flow then reports a scan with no audited pages."""
    url = normalize_url(blocked.url) or blocked.url
    return CrawlResult(
        start_url=start_url,
        final_url=blocked.url,
        registrable_domain=registrable_domain(urlsplit(blocked.url).hostname or ""),
        robots=blocked.robots,
        page_budget=page_budget,
        selected=[],
        candidates=[],
        skipped=[SkippedUrl(url=url, reason="robots")],
    )


async def _select(
    *,
    start_url: str,
    final_url: str,
    robots: RobotsRules,
    robots_by_origin: dict[str, RobotsRules],
    discovered: list[tuple[str, str]],
    page_budget: int,
    settings: Settings,
    resolver: Resolver,
) -> CrawlResult:
    """`robots` applies to the start page; every other URL is checked against its own origin's
    entry in `robots_by_origin` and skipped as robots_unchecked when it has none."""
    site = registrable_domain(urlsplit(final_url).hostname or "")
    start_norm = normalize_url(final_url) or final_url
    seen: set[str] = {start_norm}
    skipped: list[SkippedUrl] = []
    kept: list[tuple[str, str]] = []

    for raw, source in discovered:
        url = normalize_url(raw)
        if url is None:
            continue  # mailto:, tel:, javascript: — not pages
        if url in seen:
            skipped.append(SkippedUrl(url=url, reason="duplicate"))
            continue
        seen.add(url)
        if registrable_domain(urlsplit(url).hostname or "") != site:
            skipped.append(SkippedUrl(url=url, reason="off_domain"))
        elif _is_non_html(url):
            skipped.append(SkippedUrl(url=url, reason="non_html"))
        elif (rules := robots_by_origin.get(_origin(url))) is None:
            skipped.append(SkippedUrl(url=url, reason="robots_unchecked"))
        elif not is_allowed(rules, url):
            skipped.append(SkippedUrl(url=url, reason="robots"))
        elif len(kept) >= settings.crawl_max_candidates:
            skipped.append(SkippedUrl(url=url, reason="over_limit"))
        else:
            kept.append((url, source))

    patterns = group_patterns([start_norm] + [u for u, _ in kept])
    candidates = [CrawlCandidate(url=start_norm, source="start", pattern=patterns[start_norm])]
    candidates += [
        CrawlCandidate(url=u, source="link" if s == "link" else "sitemap", pattern=patterns[u])
        for u, s in kept
    ]

    selected: list[CrawlCandidate] = []
    used_patterns: set[str] = set()
    if is_allowed(robots, start_norm):
        selected.append(candidates[0])
        used_patterns.add(candidates[0].pattern)
    else:
        skipped.append(SkippedUrl(url=start_norm, reason="robots"))
    for cand in candidates[1:]:
        if len(selected) >= page_budget:
            break
        if cand.pattern in used_patterns:
            continue
        try:
            await validate_url(cand.url, settings=settings, resolver=resolver)
        except UrlRejectedError:
            skipped.append(SkippedUrl(url=cand.url, reason="ssrf"))
            continue
        selected.append(cand)
        used_patterns.add(cand.pattern)

    return CrawlResult(
        start_url=start_url,
        final_url=final_url,
        registrable_domain=site,
        robots=robots,
        page_budget=page_budget,
        selected=selected,
        candidates=candidates,
        skipped=skipped,
    )
