"""keyboard_walk against fixtures + small inline pages for edge cases (needs Chromium)."""

from __future__ import annotations

import io

import pytest
import pytest_asyncio
from PIL import Image
from playwright.async_api import Browser

from janus.core.config import Settings
from janus.models.keyboard import KeyboardIssue, KeyboardWalkResult
from janus.tools.browser import open_page
from janus.tools.keyboard import changed_pixels, keyboard_walk
from tests.expected import ExpectedIssue, MustNotFlag, cases, load_expected, negative_cases


def _png(color: tuple[int, int, int], dot: bool = False) -> bytes:
    img = Image.new("RGB", (20, 10), color)
    if dot:
        for x in range(5):
            img.putpixel((x, 0), (0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_changed_pixels() -> None:
    white = _png((255, 255, 255))
    assert changed_pixels(white, white) == 0
    assert changed_pixels(white, _png((255, 255, 255), dot=True)) == 5
    assert changed_pixels(white, _png((250, 250, 250))) == 0  # below per-pixel delta


# ---- fixtures ------------------------------------------------------------------------


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def walks(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> dict[str, KeyboardWalkResult]:
    results: dict[str, KeyboardWalkResult] = {}
    for page in load_expected().pages:
        url = f"{fixture_base_url}/{page}"
        async with open_page(url, browser=browser, settings=tool_settings) as session:
            results[page] = await keyboard_walk(session.page, settings=tool_settings)
    return results


def _hits(result: KeyboardWalkResult, rule: str, selector: str | None) -> list[KeyboardIssue]:
    return [
        i for i in result.issues if i.kind == rule and (selector is None or selector in i.selectors)
    ]


@pytest.mark.browser
@pytest.mark.parametrize(
    ("page", "issue"), cases("keyboard"), ids=[i.id for _, i in cases("keyboard")]
)
async def test_seeded_issue_detected(
    walks: dict[str, KeyboardWalkResult], page: str, issue: ExpectedIssue
) -> None:
    hits = _hits(walks[page], issue.rule, issue.selector)
    found = [(i.kind, i.selectors) for i in walks[page].issues]
    assert hits, f"{issue.id}: expected {issue.rule} on {issue.selector}; got {found}"
    assert hits[0].wcag_sc == issue.wcag_sc


@pytest.mark.browser
@pytest.mark.parametrize(
    ("page", "control"),
    negative_cases("keyboard"),
    ids=[f"{p}:{c.rule}:{c.selector}" for p, c in negative_cases("keyboard")],
)
async def test_negative_control_not_flagged(
    walks: dict[str, KeyboardWalkResult], page: str, control: MustNotFlag
) -> None:
    assert not _hits(walks[page], control.rule, control.selector), control.reason


@pytest.mark.browser
async def test_walk_shapes(walks: dict[str, KeyboardWalkResult]) -> None:
    trap = walks["03-focus-trap-modal.html"]
    assert trap.ended_by == "trap"
    assert [s.selector for s in trap.stops] == [
        "#nav-home",
        "#nav-about",
        "#ok-link",
        "#dlg-yes",
        "#dlg-no",
    ]
    for page in ("01-form-labels.html", "02-contrast.html", "04-div-button-images.html"):
        assert walks[page].ended_by == "wrapped", page
        assert walks[page].issues == [] or page == "04-div-button-images.html", (
            page,
            walks[page].issues,
        )
    assert walks["05-structure.html"].issues == []
    assert [s.selector for s in walks["01-form-labels.html"].stops] == [
        "#name",
        "#email",
        "#phone",
        "#topic",
        "#message",
        "#send",
        "#help",
    ]


@pytest.mark.browser
async def test_focus_removed_does_not_end_the_walk(walks: dict[str, KeyboardWalkResult]) -> None:
    """W3C BAD pattern: links with onFocus="blur()" must not stop the walk early."""
    walk = walks["06-focus-removed.html"]
    assert walk.ended_by == "wrapped"
    assert [s.selector for s in walk.stops] == [
        "#nav-start",
        "#nav-events",
        "#story-link",
        "#q",
        "#go",
    ]
    removed = sorted(s for i in walk.issues if i.kind == "focus_removed" for s in i.selectors)
    assert removed == ["#nav-news", "#nav-tickets"]
    assert not [i for i in walk.issues if i.kind == "unreachable_interactive"]


# ---- edge cases on inline pages --------------------------------------------------------


async def _walk_html(
    html: str, browser: Browser, base: str, settings: Settings
) -> KeyboardWalkResult:
    async with open_page(
        f"{base}/01-form-labels.html", browser=browser, settings=settings
    ) as session:
        await session.page.set_content(html)
        return await keyboard_walk(session.page, settings=settings)


ESCAPABLE_MODAL = """
<main><h1>x</h1><a id="out" href="#o">outside</a>
<div id="dlg" role="dialog"><button id="a">A</button><button id="b">B</button></div></main>
<script>
  const a = document.getElementById('a'), b = document.getElementById('b');
  document.getElementById('dlg').addEventListener('keydown', (e) => {
    if (e.key === 'Tab') { e.preventDefault(); (document.activeElement === a ? b : a).focus(); }
    if (e.key === 'Escape') { document.getElementById('out').focus(); }
  });
</script>
"""

POSITIVE_TABINDEX = """
<main><h1>x</h1><a id="first" href="#1">first</a><a id="jump" href="#2" tabindex="3">jump</a>
<span id="prog" tabindex="-1">programmatic target, not a control</span>
<span id="role-btn" role="button">no tabindex</span></main>
"""

REFOCUS_ON_BLUR = """
<main><h1>x</h1><button id="sticky">sticky</button></main>
<script>
  const s = document.getElementById('sticky');
  s.addEventListener('blur', () => setTimeout(() => s.focus(), 0));
  s.addEventListener('focusout', () => s.focus());
</script>
"""


@pytest.mark.browser
async def test_escapable_cycle_is_not_a_trap(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    result = await _walk_html(ESCAPABLE_MODAL, browser, fixture_base_url, tool_settings)
    assert result.ended_by == "cycle_escapable"
    assert not [i for i in result.issues if i.kind == "focus_trap"]


@pytest.mark.browser
async def test_positive_tabindex_and_role_without_tabindex(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    result = await _walk_html(POSITIVE_TABINDEX, browser, fixture_base_url, tool_settings)
    assert result.stops[0].selector == "#jump"  # positive tabindex goes first
    assert _hits(result, "positive_tabindex", "#jump")
    assert _hits(result, "unreachable_interactive", "#role-btn")
    assert not _hits(result, "unreachable_interactive", "#prog")


@pytest.mark.browser
async def test_script_refocus_gives_unknown_not_invisible(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    result = await _walk_html(REFOCUS_ON_BLUR, browser, fixture_base_url, tool_settings)
    sticky = [s for s in result.stops if s.selector == "#sticky"]
    assert sticky and sticky[0].focus_visible is None
    assert not _hits(result, "invisible_focus", "#sticky")


@pytest.mark.browser
async def test_max_tabs_is_respected(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    url = f"{fixture_base_url}/01-form-labels.html"
    async with open_page(url, browser=browser, settings=tool_settings) as session:
        result = await keyboard_walk(session.page, settings=tool_settings, max_tabs=3)
    assert result.ended_by == "max_tabs"
    assert len(result.stops) == 3


NATIVE_PARTS = """
<main><h1>x</h1><label for="d">Date</label><input id="d" type="date">
<video id="v" controls width="200"></video><button id="after">after</button></main>
"""

STUCK_ON_ONE = """
<main><h1>x</h1><a id="before" href="#b">before</a><button id="stuck">stuck</button>
<a id="after" href="#a">after</a></main>
<script>
  document.getElementById('stuck').addEventListener('keydown', (e) => {
    if (e.key === 'Tab') e.preventDefault();
  });
</script>
"""

RADIO_GROUPS = """
<main><h1>x</h1><form>
<input type="radio" id="a1" name="a"><label for="a1">A1</label>
<input type="radio" id="a2" name="a"><label for="a2">A2</label>
<input type="radio" id="b1" name="b"><label for="b1">B1</label>
<input type="radio" id="b2" name="b"><label for="b2">B2</label>
</form>
<form><input type="radio" id="c1" name="a"><label for="c1">same name, other form</label></form>
<div id="fake" onclick="go()">clickable div</div></main>
"""


@pytest.mark.browser
async def test_tabs_inside_one_native_control_are_not_a_trap(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    """A date input's fields and media controls take Tabs while focus stays on the element."""
    result = await _walk_html(NATIVE_PARTS, browser, fixture_base_url, tool_settings)
    assert result.ended_by == "wrapped"
    assert [s.selector for s in result.stops] == ["#d", "#v", "#after"]
    # Tabs inside a control are not counted: the Keyboard Navigator read gaps as a jump.
    assert [s.index for s in result.stops] == [0, 1, 2]
    assert not [i for i in result.issues if i.kind == "focus_trap"]


@pytest.mark.browser
async def test_focus_stuck_on_one_element_is_still_a_trap(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    result = await _walk_html(STUCK_ON_ONE, browser, fixture_base_url, tool_settings)
    assert result.ended_by == "trap"
    assert _hits(result, "focus_trap", "#stuck")


@pytest.mark.browser
async def test_radio_group_members_are_reached_by_arrow_keys(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    result = await _walk_html(RADIO_GROUPS, browser, fixture_base_url, tool_settings)
    assert [s.selector for s in result.stops] == ["#a1", "#b1", "#c1"]
    for radio in ("#a2", "#b2"):
        assert not _hits(result, "unreachable_interactive", radio), radio
    assert _hits(result, "unreachable_interactive", "#fake")  # other candidates still reported
