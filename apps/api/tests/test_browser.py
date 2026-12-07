"""The hardened page: SSRF route guard, redirect-hop validation, WebSocket blocking."""

from __future__ import annotations

import time
import uuid
from urllib.parse import quote

import pytest
from playwright.async_api import Browser
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from janus.core.config import Settings
from janus.core.ssrf import UrlRejectedError
from janus.tools.axe import run_axe
from janus.tools.browser import open_page

pytestmark = pytest.mark.browser

PAGE = "01-form-labels.html"
METADATA = "http://169.254.169.254/latest/meta-data/"

_FETCH_JS = """
async (url) => {
  try {
    const r = await fetch(url);
    return 'status:' + r.status + ':' + (await r.text()).slice(0, 40);
  }
  catch (e) { return 'error'; }
}
"""


async def test_loads_dev_allowlisted_page(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    async with open_page(
        f"{fixture_base_url}/{PAGE}", browser=browser, settings=tool_settings
    ) as session:
        assert session.status_code == 200
        assert await session.page.title() == "Fixture 01 — Contact form"
        assert session.blocked_requests == []
        ua = await session.page.evaluate("() => navigator.userAgent")
        assert ua == tool_settings.user_agent


async def test_direct_request_to_metadata_ip_is_blocked(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    async with open_page(
        f"{fixture_base_url}/{PAGE}", browser=browser, settings=tool_settings
    ) as session:
        assert await session.page.evaluate(_FETCH_JS, METADATA) == "error"
        assert any("169.254.169.254" in b for b in session.blocked_requests)


async def test_redirect_hop_to_blocked_ip_is_blocked(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    """Playwright does not re-route redirect hops; our guard follows them itself."""
    async with open_page(
        f"{fixture_base_url}/{PAGE}", browser=browser, settings=tool_settings
    ) as session:
        url = f"/__redirect?to={quote(METADATA, safe='')}"
        assert await session.page.evaluate(_FETCH_JS, url) == "error"
        assert any("169.254.169.254" in b for b in session.blocked_requests)


async def test_safe_redirect_hop_is_followed(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    async with open_page(
        f"{fixture_base_url}/{PAGE}", browser=browser, settings=tool_settings
    ) as session:
        result = await session.page.evaluate(_FETCH_JS, "/__redirect?to=/02-contrast.html")
        assert result.startswith("status:200:<!doctype html>")
        assert session.blocked_requests == []


async def test_main_document_redirect_to_blocked_ip_is_rejected(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    url = f"{fixture_base_url}/__redirect?to={quote(METADATA, safe='')}"
    with pytest.raises(UrlRejectedError) as excinfo:
        async with open_page(url, browser=browser, settings=tool_settings):
            pass
    assert excinfo.value.code == "blocked_ip"


async def test_main_document_redirect_is_resolved_before_navigation(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    url = f"{fixture_base_url}/__redirect?to=/02-contrast.html"
    async with open_page(url, browser=browser, settings=tool_settings) as session:
        assert session.start.url.endswith("/02-contrast.html")
        assert session.page.url.endswith("/02-contrast.html")


async def test_websockets_are_closed(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    async with open_page(
        f"{fixture_base_url}/{PAGE}", browser=browser, settings=tool_settings
    ) as session:
        outcome = await session.page.evaluate(
            """(url) => new Promise((resolve) => {
                 const ws = new WebSocket(url);
                 ws.onopen = () => resolve('open');
                 ws.onclose = (e) => resolve('closed:' + e.code);
                 setTimeout(() => resolve('timeout'), 5000);
               })""",
            fixture_base_url.replace("http", "ws"),
        )
        assert outcome != "open"
        assert outcome.startswith("closed")


async def test_loopback_blocked_without_dev_allowlist(
    browser: Browser, fixture_base_url: str
) -> None:
    prod_like = Settings(_env_file=None, ssrf_dev_allow_hosts=[])  # pyright: ignore[reportCallIssue]
    with pytest.raises(UrlRejectedError):
        async with open_page(f"{fixture_base_url}/{PAGE}", browser=browser, settings=prod_like):
            pass


# ---- loading: DOMContentLoaded + settle, one retry on a navigation timeout ----------------


def _fast(tool_settings: Settings) -> Settings:
    return tool_settings.model_copy(update={"nav_timeout_ms": 1_500, "nav_settle_ms": 300})


async def test_slow_subresource_does_not_fail_the_load(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    """W3C BAD regression: a slow image used to time out wait_until="load"."""
    url = f"{fixture_base_url}/__slow-image?key={uuid.uuid4().hex}&ms=5000"
    async with open_page(url, browser=browser, settings=_fast(tool_settings)) as session:
        assert await session.page.title() == "Slow image"
        assert session.nav_attempts == 1
        assert session.load_settled is False  # the settle wait gave up, the audit goes on


async def test_navigation_timeout_is_retried_once(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    # request 1 is the SSRF pre-check, 2 the first navigation (stalls), 3 the retry
    url = f"{fixture_base_url}/__stall?key={uuid.uuid4().hex}&stall=2&ms=4000"
    async with open_page(url, browser=browser, settings=_fast(tool_settings)) as session:
        assert session.nav_attempts == 2
        assert await session.page.inner_text("h1") == "Request 3"


async def test_second_navigation_timeout_is_raised(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    url = f"{fixture_base_url}/__stall?key={uuid.uuid4().hex}&stall=2,3&ms=4000"
    with pytest.raises(PlaywrightTimeoutError):
        async with open_page(url, browser=browser, settings=_fast(tool_settings)):
            pass


# ---- late rendering (single-page apps) ---------------------------------------------------


def _no_render_waits(settings: Settings) -> Settings:
    return settings.model_copy(update={"nav_idle_ms": 0, "nav_dom_quiet_max_ms": 0})


async def test_app_that_renders_after_its_fetch_is_audited_rendered(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    url = f"{fixture_base_url}/__spa?key={uuid.uuid4().hex}&ms=1200"
    async with open_page(url, browser=browser, settings=tool_settings) as session:
        assert session.render_settled is True
        assert await session.page.locator("#late").count() == 1
        axe = await run_axe(session.page, settings=tool_settings)
    labels = [v for v in axe.violations if v.rule_id == "label"]
    assert labels and labels[0].nodes[0].target == ["#late"]


async def test_without_the_render_waits_the_app_is_still_loading(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    """The control: the same page, waits off, is audited before the app renders."""
    url = f"{fixture_base_url}/__spa?key={uuid.uuid4().hex}&ms=1200"
    settings = _no_render_waits(tool_settings)
    async with open_page(url, browser=browser, settings=settings) as session:
        assert await session.page.locator("#late").count() == 0


@pytest.mark.parametrize(("mode", "settled"), [("text", False), ("attr", True), ("beacon", True)])
async def test_a_page_that_never_stops_changing_is_bounded(
    browser: Browser, fixture_base_url: str, tool_settings: Settings, mode: str, settled: bool
) -> None:
    settings = tool_settings.model_copy(
        update={"nav_idle_ms": 1_000, "nav_dom_quiet_ms": 300, "nav_dom_quiet_max_ms": 1_000}
    )
    started = time.monotonic()
    async with open_page(
        f"{fixture_base_url}/__busy?mode={mode}", browser=browser, settings=settings
    ) as session:
        elapsed = time.monotonic() - started
        assert session.render_settled is settled
        assert await session.page.locator("h1").count() == 1
    # text changes run the DOM wait to its cap; a restyle (carousel) or image beacons
    # (analytics) do not count, so those pages settle without waiting out the caps
    assert elapsed < 6.0
