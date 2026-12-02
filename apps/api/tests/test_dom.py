"""element_snapshots on fixture pages (Chromium)."""

from __future__ import annotations

from playwright.async_api import Browser

from curbcut.core.config import Settings
from curbcut.tools.browser import open_page
from curbcut.tools.dom import element_snapshots


async def test_snapshots_fixture_01(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    url = f"{fixture_base_url}/01-form-labels.html"
    async with open_page(url, browser=browser, settings=tool_settings) as session:
        snaps = await element_snapshots(
            session.page,
            0,
            ["#email", "#email", "html", "button", "#missing", "a >>> b"],
            settings=tool_settings,
        )
    by_sel = {s.selector: s for s in snaps}
    assert list(by_sel) == ["#email", "html", "button", "#missing", "a >>> b"]  # deduplicated

    email = by_sel["#email"]
    assert email.patchable and email.complete
    assert email.outer_html == '<input id="email" type="email">'
    assert email.parent_tag == '<div class="field">'
    assert "Email" in email.context_text
    assert email.styles["color"]

    html = by_sel["html"]
    assert html.patchable and not html.complete  # container: opening tag only
    assert html.outer_html == '<html lang="en">'

    assert by_sel["button"].matches == 2 and not by_sel["button"].patchable
    assert by_sel["#missing"].matches == 0
    assert by_sel["a >>> b"].error is not None


async def test_long_element_is_opening_tag_only(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    settings = tool_settings.model_copy(update={"fix_max_element_chars": 40})
    url = f"{fixture_base_url}/03-focus-trap-modal.html"
    async with open_page(url, browser=browser, settings=settings) as session:
        [dialog] = await element_snapshots(session.page, 0, ["#newsletter"], settings=settings)
    assert not dialog.complete
    assert dialog.outer_html.startswith('<div id="newsletter"')
    assert dialog.outer_html.endswith(">") and "<h2" not in dialog.outer_html


async def test_no_selectors(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    url = f"{fixture_base_url}/01-form-labels.html"
    async with open_page(url, browser=browser, settings=tool_settings) as session:
        assert await element_snapshots(session.page, 0, [], settings=tool_settings) == []
