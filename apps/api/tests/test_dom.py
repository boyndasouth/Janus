"""element_snapshots on fixture pages (Chromium)."""

from __future__ import annotations

from playwright.async_api import Browser

from janus.agents.fix_author import editable_snapshots
from janus.agents.fix_rules import ClusterFixContext, FixContext, validate_output
from janus.core.config import Settings
from janus.models.remediation import FixAuthorOutput
from janus.tools.browser import open_page
from janus.tools.dom import element_snapshots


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


async def test_style_rules_list_a_page_rule_that_beats_the_own_selector(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    url = f"{fixture_base_url}/12-consent-banner.html"
    async with open_page(url, browser=browser, settings=tool_settings) as session:
        [link] = await element_snapshots(session.page, 0, ["#cookie-more"], settings=tool_settings)
    # `#onetrust-banner-sdk .more` (id + class) beats `#cookie-more`; `a { color }` does not
    assert [(r.selector, r.declarations) for r in link.style_rules] == [
        ("#onetrust-banner-sdk .more", "color: rgb(176, 176, 176)")
    ]


async def test_style_rules_skip_the_own_selector_and_weaker_rules(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    url = f"{fixture_base_url}/02-contrast.html"
    async with open_page(url, browser=browser, settings=tool_settings) as session:
        snaps = await element_snapshots(
            session.page, 0, ["#low-contrast-text", "#footer-link"], settings=tool_settings
        )
    assert [s.style_rules for s in snaps] == [[], []]


async def test_no_selectors(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    url = f"{fixture_base_url}/01-form-labels.html"
    async with open_page(url, browser=browser, settings=tool_settings) as session:
        assert await element_snapshots(session.page, 0, [], settings=tool_settings) == []


async def test_label_sources_beside_form_controls(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    url = f"{fixture_base_url}/08-label-duplicates.html"
    async with open_page(url, browser=browser, settings=tool_settings) as session:
        snaps = await element_snapshots(
            session.page,
            0,
            ["#city", 'input[name="postcode"]', "#age", "#email8", "#save"],
            settings=tool_settings,
        )
        by_sel = {s.selector: s for s in snaps}
        [city] = by_sel["#city"].label_sources
        assert city.text == "City"
        assert city.outer_html == '<span class="hint">City</span>'
        assert await session.page.locator(city.selector).count() == 1  # unique, usable selector
        [postcode] = by_sel['input[name="postcode"]'].label_sources
        assert postcode.text == "Postcode"
    assert by_sel["#age"].label_sources == []  # the paragraph is not beside the input
    assert by_sel["#email8"].label_sources == []  # its <label for> already names it
    assert by_sel["#save"].label_sources == []  # not a form control


async def test_fixture08_aria_label_only_where_no_visible_text_is_beside(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    """The Fix Author's aria-label on #city / postcode copies the visible hint beside them
    (Flash-Lite did this): rejected, with the <label for> hint. #age has no text beside it,
    so aria-label stays allowed there."""
    url = f"{fixture_base_url}/08-label-duplicates.html"
    postcode = 'input[name="postcode"]'
    async with open_page(url, browser=browser, settings=tool_settings) as session:
        snaps = await element_snapshots(
            session.page, 0, ["#city", postcode, "#age"], settings=tool_settings
        )
    cluster = ClusterFixContext(
        cluster_id="c1", patch_types=frozenset({"attr", "html"}),
        snapshots=editable_snapshots(snaps),
    )  # fmt: skip
    ctx = FixContext(clusters={"c1": cluster}, max_diff_chars=600, max_css_chars=800)

    def named(selector: str, name: str) -> FixAuthorOutput:
        edit = {"page_index": 0, "selector": selector, "set": {"aria-label": name}}
        draft = {"cluster_id": "c1", "patch_type": "attr", "rationale": "r", "attr_edits": [edit]}
        return FixAuthorOutput.model_validate({"fixes": [draft]})

    for selector, name in (("#city", "City"), (postcode, "Postcode")):
        errors = " | ".join(validate_output(named(selector, name), ctx))
        assert "aria-label repeats text already shown beside the control" in errors, selector
    assert validate_output(named("#age", "Age"), ctx) == []
