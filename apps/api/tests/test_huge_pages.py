"""Huge-page hardening: linear selectors, a partial keyboard walk, a time limit per check."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from playwright.async_api import Browser

from janus.core.config import Settings
from janus.flows.run import run_scan
from janus.tools.browser import open_page
from janus.tools.dom_js import SELECTOR_JS
from janus.tools.keyboard import keyboard_walk
from tests.llm_fakes import Events
from tests.test_scan_flow import flow_settings

pytestmark = pytest.mark.browser

# The selector builder before the cache (kept here as the reference: same output, quadratic).
_REFERENCE_SEL_JS = r"""
const uniqueId = (el) => el.id && document.querySelectorAll('#' + CSS.escape(el.id)).length === 1;
const sel = (el) => {
  if (uniqueId(el)) return '#' + CSS.escape(el.id);
  const parts = [];
  let node = el;
  while (node && node.nodeType === 1 && node !== document.documentElement) {
    if (uniqueId(node)) { parts.unshift('#' + CSS.escape(node.id)); return parts.join(' > '); }
    const tag = node.tagName.toLowerCase();
    const parent = node.parentElement;
    if (!parent) { parts.unshift(tag); break; }
    const same = [...parent.children].filter((c) => c.tagName === node.tagName);
    parts.unshift(same.length > 1 ? `${tag}:nth-of-type(${same.indexOf(node) + 1})` : tag);
    node = parent;
  }
  return ['html', ...parts].join(' > ');
};
"""

_ALL = "return [...document.querySelectorAll('body *')].map(sel); }"

MIXED = (
    """
<main id="m"><h1>x</h1><p>a</p><p id="dup">b</p><p id="dup">c</p>
<table><tbody>"""
    + "".join(
        f'<tr><td>{i}</td><td><input aria-label="v{i}"></td><td><a href="#{i}">go</a></td></tr>'
        for i in range(150)
    )
    + """</tbody></table>
<ul><li>1</li><li id="only">2</li><li>3</li></ul><div><span>s</span><b>b</b><span>t</span></div>
<section><div><div><button>deep</button></div></div></section></main>
"""
)


async def _page(browser: Browser, base: str, settings: Settings, html: str) -> Any:
    """A guarded page whose content tests replace with `html` (set_content)."""
    return open_page(f"{base}/01-form-labels.html", browser=browser, settings=settings)


async def test_cached_selectors_match_the_reference(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    async with await _page(browser, fixture_base_url, tool_settings, MIXED) as session:
        await session.page.set_content(MIXED)
        new = await session.page.evaluate("() => {" + SELECTOR_JS + _ALL)
        old = await session.page.evaluate("() => {" + _REFERENCE_SEL_JS + _ALL)
    assert len(new) > 450
    assert new == old


async def test_reset_keeps_a_long_lived_sel_correct_after_dom_changes(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    html = "<main><div><span>a</span><span>b</span></div></main>"
    # a long-lived `sel`, like the keyboard walk's focus listener, aimed at one fixed element
    install = (
        "() => {" + SELECTOR_JS + "const target = document.querySelectorAll('span')[1];"
        " window.__selOf = (reset) => { if (reset) resetSel(); return sel(target); }; }"
    )
    async with await _page(browser, fixture_base_url, tool_settings, html) as session:
        page = session.page
        await page.set_content(html)
        await page.evaluate(install)
        before = await page.evaluate("() => window.__selOf(false)")
        await page.evaluate(
            "() => document.querySelector('div').prepend(document.createElement('span'))"
        )
        stale = await page.evaluate("() => window.__selOf(false)")
        fresh = await page.evaluate("() => window.__selOf(true)")
    assert before == "html > body > main > div > span:nth-of-type(2)"
    assert stale == before, "the cache is per call: without a reset it does not see the change"
    assert fresh == "html > body > main > div > span:nth-of-type(3)"


async def test_keyboard_walk_stops_at_its_time_limit_and_keeps_the_result(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    settings = tool_settings.model_copy(update={"keyboard_walk_max_s": 0.0})
    url = f"{fixture_base_url}/01-form-labels.html"
    async with open_page(url, browser=browser, settings=settings) as session:
        result = await keyboard_walk(session.page, settings=settings)
    assert result.ended_by == "time_limit"
    assert result.stops == []


async def test_a_slow_check_fails_alone_with_check_timeout(
    fixture_base_url: str, tool_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def slow_axe(*_: Any, **__: Any) -> Any:
        await asyncio.sleep(30)

    monkeypatch.setattr("janus.flows.scan_flow.run_axe", slow_axe)
    settings = flow_settings(tool_settings, tool_timeout_s=0.5)
    events = Events()
    state = await run_scan(
        f"{fixture_base_url}/04-div-button-images.html",
        settings=settings,
        page_budget=1,
        emit=events,
        use_llm=False,
    )
    failed = [p for t, _, p in events.items if t == "tool.failed"]
    assert [(p["tool"], p["code"]) for p in failed] == [("run_axe", "check_timeout")]
    finished = {p["tool"] for t, _, p in events.items if t == "tool.finished"}
    assert {"aria_snapshot", "keyboard_walk", "capture_images"} <= finished
    assert state.pages[0].status != "not_audited"
