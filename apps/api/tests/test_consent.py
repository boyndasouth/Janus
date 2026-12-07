"""Consent banners: audited by axe, hidden (and restored) for the keyboard walk and screenshots."""

from __future__ import annotations

import pytest
from playwright.async_api import Browser

from janus.agents.report import deterministic_report
from janus.core.config import Settings
from janus.flows.run import run_scan
from janus.tools.axe import run_axe
from janus.tools.browser import open_page
from janus.tools.consent import consent_banner_hidden, hide_consent_banner
from janus.tools.keyboard import keyboard_walk
from tests.llm_fakes import Events
from tests.test_scan_flow import flow_settings

pytestmark = pytest.mark.browser

PAGE = "edge/consent-banner.html"


async def test_axe_audits_the_banner_as_it_is(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    url = f"{fixture_base_url}/{PAGE}"
    async with open_page(url, browser=browser, settings=tool_settings) as session:
        axe = await run_axe(session.page, settings=tool_settings)
    names = [v for v in axe.violations if v.rule_id == "button-name"]
    assert names and names[0].nodes[0].target == ["#close"]


async def test_the_walk_without_hiding_ends_in_the_dialog(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    """The control: the dialog keeps focus, which the walk reports as a trap."""
    url = f"{fixture_base_url}/{PAGE}"
    async with open_page(url, browser=browser, settings=tool_settings) as session:
        await session.page.focus("#accept")
        walk = await keyboard_walk(session.page, settings=tool_settings)
    assert walk.ended_by == "trap"


async def test_hidden_for_the_walk_then_restored(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    url = f"{fixture_base_url}/{PAGE}"
    async with open_page(url, browser=browser, settings=tool_settings) as session:
        page = session.page
        async with consent_banner_hidden(page) as name:
            assert name == "OneTrust"
            assert not await page.locator("#onetrust-banner-sdk").is_visible()
            walk = await keyboard_walk(page, settings=tool_settings)
        assert await page.locator("#onetrust-banner-sdk").is_visible(), "shown again after"
        axe = await run_axe(page, settings=tool_settings)
    assert walk.ended_by != "trap"
    assert not [i for i in walk.issues if i.kind == "focus_trap"]
    assert {"#hours", "#events"} <= {s.selector for s in walk.stops}
    assert [v for v in axe.violations if v.rule_id == "button-name"], "later checks see it"


async def test_a_home_made_banner_is_not_hidden(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    url = f"{fixture_base_url}/01-form-labels.html"
    async with open_page(url, browser=browser, settings=tool_settings) as session:
        await session.page.set_content(
            '<main><h1>x</h1></main><div id="cookie-notice" role="dialog">'
            "We use cookies <button>OK</button></div>"
        )
        assert await hide_consent_banner(session.page) is None
        assert await session.page.locator("#cookie-notice").is_visible()


async def test_scan_records_the_banner_and_asks_for_a_manual_check(
    fixture_base_url: str, tool_settings: Settings
) -> None:
    state = await run_scan(
        f"{fixture_base_url}/{PAGE}",
        settings=flow_settings(tool_settings),
        page_budget=1,
        emit=Events(),
        use_llm=False,
    )
    page = state.pages[0]
    assert page.consent_banner == "OneTrust"
    assert not [e for e in page.evidence if e.kind == "focus_trap"]
    assert [e for e in page.evidence if e.kind == "button-name"], "the banner was still audited"
    report = deterministic_report(state)
    item = [c for c in report.manual_checklist if c.id == "consent_banner"]
    assert item and item[0].triggered_by == ["consent_banner"]
