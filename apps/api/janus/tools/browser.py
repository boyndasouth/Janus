"""Hardened Playwright browser/page helpers shared by every browser tool.

Safety (SPEC §10):
- every http(s) request from the page goes through an SSRF route guard; redirects are followed
  by the guard itself (route.fetch(max_redirects=0)) so each hop is validated before it is
  requested; Playwright would otherwise not re-route redirect hops
- service workers blocked (they bypass routing), WebSockets closed, downloads refused
- media autoplay disabled, navigation timeout from settings

Loading: navigation ends at `nav_wait_until` (DOMContentLoaded by default), then waits up to
`nav_settle_ms` for the load event, so a slow image or ad cannot time out the audit. A navigation
timeout is retried `nav_retries` times before it is raised.
- a response listener audits server_addr() as defense in depth
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

import httpx
from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    Response,
    Route,
    WebSocketRoute,
    async_playwright,
)
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from janus.core.config import Settings
from janus.core.ssrf import (
    HopCheck,
    Resolver,
    UrlRejectedError,
    is_blocked_ip,
    safe_get,
    system_resolver,
    validate_url,
)
from janus.models.ssrf import ValidatedUrl

_REDIRECT_CODES = {301, 302, 303, 307, 308}


@asynccontextmanager
async def launch_browser() -> AsyncGenerator[Browser]:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=True,
            args=["--autoplay-policy=user-gesture-required"],
        )
        try:
            yield browser
        finally:
            await browser.close()


@dataclass
class PageSession:
    page: Page
    start: ValidatedUrl
    """The main document URL after server redirects were resolved and validated."""
    status_code: int | None
    blocked_requests: list[str] = field(default_factory=list[str])
    """Requests the SSRF guard refused (URL + reason)."""
    nav_attempts: int = 1
    """Navigations needed (more than 1 after a timeout was retried)."""
    load_settled: bool = True
    """False when the load event had not fired by the end of the settle time."""


class _SsrfGuard:
    def __init__(self, settings: Settings, resolver: Resolver) -> None:
        self._settings = settings
        self._resolver = resolver
        self._cache: dict[tuple[str, int, str], UrlRejectedError | None] = {}
        self.blocked: list[str] = []

    async def check(self, url: str) -> None:
        parts = urlsplit(url)
        key = (parts.hostname or "", parts.port or 0, parts.scheme)
        if key not in self._cache:
            try:
                await validate_url(url, settings=self._settings, resolver=self._resolver)
                self._cache[key] = None
            except UrlRejectedError as exc:
                self._cache[key] = exc
        error = self._cache[key]
        if error is not None:
            raise error

    async def handle_route(self, route: Route) -> None:
        request = route.request
        current = request.url
        method = request.method
        try:
            for _ in range(self._settings.max_redirects + 1):
                await self.check(current)
                response = await route.fetch(
                    url=current,
                    method=method,
                    max_redirects=0,
                    timeout=self._settings.nav_timeout_ms,
                )
                location = response.headers.get("location")
                if response.status in _REDIRECT_CODES and location:
                    if response.status in (301, 302, 303):
                        method = "GET"
                    current = urljoin(current, location)
                    continue
                await route.fulfill(response=response)
                return
            self.blocked.append(f"{request.url} (too many redirects)")
            await route.abort("blockedbyclient")
        except UrlRejectedError as exc:
            self.blocked.append(f"{current} ({exc.code})")
            await _abort_quietly(route, "blockedbyclient")
        except PlaywrightError:
            await _abort_quietly(route, "failed")

    async def audit_response(self, response: Response) -> None:
        try:
            addr = await response.server_addr()
        except PlaywrightError:
            return
        if addr is None:
            return
        host = (urlsplit(response.url).hostname or "").lower()
        if host in self._settings.ssrf_dev_allow_hosts:
            return
        if is_blocked_ip(addr["ipAddress"]):
            self.blocked.append(f"{response.url} (served from non-public address)")


async def _abort_quietly(route: Route, reason: str) -> None:
    try:
        await route.abort(reason)
    except PlaywrightError:
        pass  # page already closed or request already handled


async def _close_websocket(ws: WebSocketRoute) -> None:
    await ws.close(code=1008, reason="WebSockets are disabled by Janus")


@asynccontextmanager
async def open_page(
    url: str,
    *,
    browser: Browser,
    settings: Settings,
    resolver: Resolver = system_resolver,
    http_client: httpx.AsyncClient | None = None,
    check_hop: HopCheck | None = None,
) -> AsyncGenerator[PageSession]:
    """Validate `url`, resolve its redirect chain safely, and yield a loaded, guarded page.

    `check_hop` is passed to `safe_get`: it runs on every hop before that hop is requested."""
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient()
    try:
        pre = await safe_get(
            url,
            client=client,
            settings=settings,
            resolver=resolver,
            read_body=False,
            check_hop=check_hop,
        )
    finally:
        if owns_client:
            await client.aclose()

    context = await browser.new_context(
        user_agent=settings.user_agent,
        viewport={"width": settings.viewport_width, "height": settings.viewport_height},
        service_workers="block",
        accept_downloads=False,
        bypass_csp=True,  # needed to inject axe on pages with a strict CSP
        locale="en-US",
    )
    guard = _SsrfGuard(settings, resolver)
    await context.route("**/*", guard.handle_route)
    await context.route_web_socket("**/*", _close_websocket)
    context.set_default_navigation_timeout(settings.nav_timeout_ms)
    context.set_default_timeout(settings.nav_timeout_ms)
    try:
        page, response, attempts = await _navigate(context, guard, pre.final.url, settings)
        yield PageSession(
            page=page,
            start=pre.final,
            status_code=response.status if response else None,
            blocked_requests=guard.blocked,
            nav_attempts=attempts,
            load_settled=await _settle(page, settings),
        )
    finally:
        await context.close()


async def _navigate(
    context: BrowserContext, guard: _SsrfGuard, url: str, settings: Settings
) -> tuple[Page, Response | None, int]:
    """Navigate, retrying a timeout on a fresh page: the timed-out attempt's request is still
    pending in the route guard, and its late abort would cancel a retry on the same page."""
    attempts = max(0, settings.nav_retries) + 1
    for attempt in range(1, attempts + 1):
        page = await context.new_page()
        page.on("response", guard.audit_response)
        try:
            return page, await page.goto(url, wait_until=settings.nav_wait_until), attempt
        except PlaywrightTimeoutError:
            await page.close()
            if attempt == attempts:
                raise
    raise AssertionError("unreachable")


async def _settle(page: Page, settings: Settings) -> bool:
    if settings.nav_wait_until in ("load", "networkidle") or settings.nav_settle_ms <= 0:
        return True
    try:
        await page.wait_for_load_state("load", timeout=settings.nav_settle_ms)
    except PlaywrightTimeoutError:
        return False
    return True
