"""The web app in a real browser: the full scan flow, keyboard use, and axe on every page and
tab in both colour themes (SPEC §9: Janus must pass its own audit).

Order matters inside this module: the flow creates the scan the later tests read, and the
rate-limit test (last) uses up the anonymous hourly allowance.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest
import pytest_asyncio
from playwright.async_api import Browser, BrowserContext, Page

from janus.core.config import Settings
from janus.tools.axe import run_axe
from tests_e2e.conftest import WEB

pytestmark = pytest.mark.e2e

FIXTURE = "http://fixtures:8080/01-form-labels.html"
API_DIRECT = "http://api:8000"
TABS = ["Issues", "Fixes", "Report", "Needs a human"]
AGENTS = [
    "Crawl Planner", "Auditor", "Keyboard Navigator", "Vision Inspector",
    "Screen Reader Simulator", "Triage Lead", "Fix Author", "Verifier",
    "Compliance Reporter", "Honesty Critic",
]  # fmt: skip
SCAN_TIMEOUT_MS = 240_000


async def context(browser: Browser, *, dark: bool = False) -> BrowserContext:
    return await browser.new_context(
        viewport={"width": 1280, "height": 900},
        color_scheme="dark" if dark else "light",
        permissions=["clipboard-read", "clipboard-write"],
    )


async def hydrated(page: Page) -> None:
    """The header's auth area renders only after hydration: a reliable 'JS is live' signal."""
    await page.get_by_role("button", name="Sign in with GitHub").first.wait_for(timeout=60_000)


async def assert_axe_clean(page: Page, settings: Settings, where: str) -> None:
    result = await run_axe(page, settings=settings)
    found = [
        f"{v.rule_id} ({v.impact}): {[n.target for n in v.nodes][:5]} - {v.help}"
        for v in result.violations
    ]
    assert not found, f"axe violations on {where}:\n" + "\n".join(found)


@dataclass
class Scan:
    id: str
    slug: str
    page: Page


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def scan(browser: Browser) -> AsyncIterator[Scan]:
    """Start a scan from the landing page with the keyboard and wait until it finishes."""
    ctx = await context(browser)
    page = await ctx.new_page()
    await page.goto(f"{WEB}/")
    await hydrated(page)
    field = page.get_by_label("Website address")
    await field.fill(FIXTURE)
    await page.get_by_label("Pages to audit").select_option("1")
    await field.press("Enter")
    await page.wait_for_url(re.compile(r"/scan/[0-9a-f-]+\?slug="), timeout=60_000)
    match = re.search(r"/scan/([0-9a-f-]+)\?slug=([^&#]+)", page.url)
    assert match, page.url
    await page.get_by_text("Completed", exact=True).first.wait_for(timeout=SCAN_TIMEOUT_MS)
    await page.get_by_role("tab", name=re.compile("^Issues")).wait_for()
    try:
        yield Scan(id=match.group(1), slug=match.group(2), page=page)
    finally:
        await ctx.close()


# ---- landing -----------------------------------------------------------------------------


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
async def test_landing_keyboard_and_axe(browser: Browser, settings: Settings, dark: bool) -> None:
    ctx = await context(browser, dark=dark)
    page = await ctx.new_page()
    await page.goto(f"{WEB}/")
    await hydrated(page)
    await page.keyboard.press("Tab")
    assert await page.evaluate("document.activeElement.textContent") == "Skip to content"
    await page.keyboard.press("Enter")
    assert await page.evaluate("document.activeElement.id") == "main"
    # the URL field and the Scan button are reachable with Tab, in order
    for _ in range(12):
        await page.keyboard.press("Tab")
        if await page.evaluate("document.activeElement.getAttribute('name')") == "url":
            break
    else:
        pytest.fail("Tab never reached the URL field")
    await page.keyboard.press("Tab")
    assert await page.evaluate("document.activeElement.textContent.trim()") == "Scan"
    # an empty submit puts the message next to the field and focus back on it
    await page.keyboard.press("Enter")
    await page.get_by_text("Enter the address of the site to scan.").wait_for()
    assert await page.evaluate("document.activeElement.getAttribute('aria-invalid')") == "true"
    await assert_axe_clean(page, settings, f"/ with a field error ({'dark' if dark else 'light'})")
    await ctx.close()


# ---- the live view -------------------------------------------------------------------------


async def test_live_view_after_the_scan(scan: Scan, settings: Settings) -> None:
    page = scan.page
    assert await page.locator("h1").inner_text() == "fixtures:8080"
    score = page.get_by_role("region", name="Automated score")
    assert re.search(r"Before\s*\d+\s*After\s*\d+", await score.inner_text(), re.I)
    assert "verified" in await score.inner_text()
    timeline = await page.get_by_role("region", name="Timeline").inner_text()
    assert "Scan completed" in timeline and "Verifier" in timeline
    await assert_axe_clean(page, settings, "/scan (finished, Issues tab)")


async def test_agent_graph_is_read_once(scan: Scan) -> None:
    """The drawn graph is aria-hidden with nothing focusable inside; the agent names reach the
    accessibility tree exactly once, from the visually hidden list."""
    page = scan.page
    canvas = await page.evaluate(
        """() => {
          const root = document.querySelector('.react-flow');
          const focusable = [...root.querySelectorAll(
            'a[href], button, input, select, textarea, [tabindex]')].filter(e => e.tabIndex >= 0);
          return { hidden: !!root.closest('[aria-hidden="true"]'), focusable: focusable.length };
        }"""
    )
    assert canvas == {"hidden": True, "focusable": 0}
    tree = await page.get_by_role("region", name="Agents").aria_snapshot()
    for name in AGENTS:
        count = len(re.findall(rf"\b{re.escape(name)}\b", tree))
        assert count == 1, f"{name} appears {count} times in the accessibility tree:\n{tree}"


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
async def test_every_tab_passes_axe(
    browser: Browser, scan: Scan, settings: Settings, dark: bool
) -> None:
    ctx = await context(browser, dark=dark)
    page = await ctx.new_page()
    await page.goto(f"{WEB}/scan/{scan.id}?slug={scan.slug}")
    await page.get_by_role("tab", name=re.compile("^Issues")).wait_for(timeout=60_000)
    await page.get_by_text("Completed", exact=True).first.wait_for(timeout=60_000)
    for tab in TABS:
        await page.get_by_role("tab", name=re.compile(f"^{tab}")).click()
        await page.wait_for_timeout(300)
        await assert_axe_clean(page, settings, f"/scan {tab} tab ({'dark' if dark else 'light'})")
    await ctx.close()


async def test_tab_contents_and_keyboard(scan: Scan) -> None:
    page = scan.page
    issues = page.get_by_role("tab", name=re.compile("^Issues"))
    await issues.click()
    await issues.press("ArrowRight")
    fixes = page.get_by_role("tab", name=re.compile("^Fixes"))
    assert await fixes.get_attribute("aria-selected") == "true"
    panel = page.get_by_role("tabpanel")
    await panel.get_by_text("Verified", exact=True).first.wait_for()
    headers = await panel.get_by_role("columnheader").all_inner_texts()
    assert "BEFORE" in [h.upper() for h in headers] and "AFTER" in [h.upper() for h in headers]
    await fixes.press("ArrowRight")
    await (
        page.get_by_role("tabpanel")
        .get_by_text("What automated testing cannot tell you")
        .wait_for(timeout=30_000)
    )
    await page.keyboard.press("ArrowRight")
    await page.get_by_role("tabpanel").get_by_text("Always check by hand").wait_for()


async def test_share_link_opens_the_read_only_report(
    browser: Browser, scan: Scan, settings: Settings
) -> None:
    page = scan.page
    await page.get_by_role("button", name="Copy share link").click()
    await page.get_by_text("Link copied.").wait_for()
    link = await page.evaluate("navigator.clipboard.readText()")
    assert link == f"{WEB}/r/{scan.slug}"
    for dark in (False, True):
        ctx = await context(browser, dark=dark)  # a fresh visitor: no session, only the link
        other = await ctx.new_page()
        await other.goto(link)
        assert await other.locator("h1").inner_text() == "fixtures:8080"
        await other.get_by_role("tab", name=re.compile("^Fixes")).click()
        await other.get_by_role("tabpanel").get_by_text("Verified", exact=True).first.wait_for()
        await assert_axe_clean(other, settings, f"/r/<slug> ({'dark' if dark else 'light'})")
        await ctx.close()


async def test_rescan_and_compare(browser: Browser, scan: Scan, settings: Settings) -> None:
    """Scan the same page again from the finished scan, then open the comparison (no change on a
    fixture, so nothing is new and nothing is gone)."""
    page = scan.page
    await page.goto(f"{WEB}/scan/{scan.id}?slug={scan.slug}")
    await page.get_by_role("button", name="Scan again").click()
    await page.wait_for_url(re.compile(r"/scan/[0-9a-f-]+\?slug=.+&earlier_slug="), timeout=60_000)
    assert scan.id not in page.url.split("?")[0]
    await page.get_by_text("Completed", exact=True).first.wait_for(timeout=SCAN_TIMEOUT_MS)
    link = page.get_by_role("link", name="Compare with the earlier scan")
    href = await link.get_attribute("href")
    assert href and f"with={scan.id}" in href and "with_slug=" in href, href
    for dark in (False, True):
        ctx = await context(browser, dark=dark)  # a fresh visitor with only the link
        other = await ctx.new_page()
        await other.goto(f"{WEB}{href}")
        await other.get_by_role("heading", name="Automated checks").wait_for(timeout=60_000)
        assert await other.locator("h1").inner_text() == "fixtures:8080"
        new = other.get_by_role("region", name=re.compile("^New"))
        assert "Nothing new was found." in await new.first.inner_text()
        assert "fixed" not in (await other.locator("main").inner_text()).lower()
        theme = "dark" if dark else "light"
        await assert_axe_clean(other, settings, f"/scan/<id>/compare ({theme})")
        await ctx.close()


# ---- other pages -----------------------------------------------------------------------------


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("/how-it-works", "Measured, not claimed"),
        ("/bot", "Opting out with robots.txt"),
        ("/dashboard", "Sign in with GitHub to keep a history"),
        ("/r/not-a-real-link", "Not found"),
    ],
)
async def test_pages_pass_axe(
    browser: Browser, settings: Settings, path: str, text: str, dark: bool
) -> None:
    ctx = await context(browser, dark=dark)
    page = await ctx.new_page()
    await page.goto(f"{WEB}{path}")
    await hydrated(page)
    await page.get_by_text(text).first.wait_for()
    await assert_axe_clean(page, settings, f"{path} ({'dark' if dark else 'light'})")
    await ctx.close()


async def test_reduced_motion_stops_the_pulse(browser: Browser) -> None:
    ctx = await browser.new_context(reduced_motion="reduce")
    page = await ctx.new_page()
    await page.goto(f"{WEB}/")
    duration = await page.evaluate(
        """() => {
          const el = document.createElement('div');
          el.className = 'agent-active';
          document.body.append(el);
          return getComputedStyle(el).animationDuration;
        }"""
    )
    assert duration in ("1e-05s", "0.01ms", "1e-5s"), duration
    await ctx.close()


# ---- last: uses up the anonymous hourly limit --------------------------------------------------


async def test_rate_limit_message(browser: Browser, scan: Scan, settings: Settings) -> None:
    # the flow and the re-scan used some of the 3 anonymous scans per hour; spend the rest
    async with httpx.AsyncClient(base_url=API_DIRECT, timeout=30) as api:
        for name in ("03-focus-trap-modal.html", "04-div-button-images.html"):
            r = await api.post(
                "/api/scans", json={"url": f"http://fixtures:8080/{name}", "pages": 1}
            )
            if r.status_code == 429:
                break
            assert r.status_code in (200, 201), r.text
    ctx = await context(browser)
    page = await ctx.new_page()
    await page.goto(f"{WEB}/")
    await hydrated(page)
    await page.get_by_label("Website address").fill("http://fixtures:8080/06-focus-removed.html")
    await page.get_by_role("button", name="Scan").click()
    alert = page.get_by_role("form", name="Scan a website").get_by_role("alert")
    await alert.wait_for(timeout=30_000)
    text = await alert.inner_text()
    assert "Hourly scan limit reached. Try again in about" in text
    assert "Signed-in users can run 10 scans an hour." in text
    await assert_axe_clean(page, settings, "/ with the rate-limit alert")
    await ctx.close()
