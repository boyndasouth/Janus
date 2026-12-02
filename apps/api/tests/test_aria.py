"""aria_snapshot: parser unit tests on recorded snapshots + fixture tests in Chromium."""

from __future__ import annotations

import pytest
import pytest_asyncio
from playwright.async_api import Browser

from curbcut.core.config import Settings
from curbcut.models.aria import AriaIssue, AriaSnapshotResult
from curbcut.tools.aria import analyze, aria_snapshot, parse_aria_snapshot
from curbcut.tools.browser import open_page
from tests.expected import ExpectedIssue, MustNotFlag, cases, load_expected, negative_cases

# Recorded from Playwright 1.65.2 on fixtures/03-focus-trap-modal.html
RECORDED_03 = """\
- banner:
  - navigation "Main":
    - link "Home":
      - /url: "#home"
    - link "About":
      - /url: "#about"
- main:
  - heading "Newsletter" [level=1]
  - paragraph:
    - text: Read our
    - link "archive":
      - /url: "#archive"
    - text: before subscribing.
  - dialog "Join our newsletter":
    - heading "Join our newsletter" [level=2]
    - button "Subscribe"
    - button "Not now"
"""

TRICKY = """\
- heading "Say \\"hi\\" [now]" [level=2]
- text: yes
- paragraph: "2026"
- button "Help": "?"
- checkbox "Agree" [checked=mixed] [disabled]
- button:
  - img
- link:
  - /url: /x
- navigation
- navigation
"""


def _settings() -> Settings:
    return Settings(_env_file=None)  # pyright: ignore[reportCallIssue]


def test_parse_recorded_snapshot() -> None:
    tree = parse_aria_snapshot(RECORDED_03)
    assert [n.role for n in tree] == ["banner", "main"]
    nav = tree[0].children[0]
    assert (nav.role, nav.name) == ("navigation", "Main")
    assert nav.children[0].props == {"url": "#home"}
    dialog = tree[1].children[2]
    assert (dialog.role, dialog.name) == ("dialog", "Join our newsletter")
    assert [c.name for c in dialog.children] == ["Join our newsletter", "Subscribe", "Not now"]
    headings, landmarks, issues = analyze(tree, settings=_settings())
    assert [(h.level, h.name) for h in headings] == [(1, "Newsletter"), (2, "Join our newsletter")]
    assert [lm.role for lm in landmarks] == ["banner", "navigation", "main"]
    assert issues == []


def test_parse_tricky_values() -> None:
    tree = parse_aria_snapshot(TRICKY)
    assert tree[0].name == 'Say "hi" [now]'
    assert tree[0].attrs == {"level": "2"}
    assert (tree[1].role, tree[1].name) == ("text", "yes")  # stays a string, not True
    assert tree[2].text == "2026"  # stays a string, not int
    assert (tree[3].name, tree[3].text) == ("Help", "?")
    assert tree[4].attrs == {"checked": "mixed", "disabled": ""}
    _, _, issues = analyze(tree, settings=_settings())
    kinds = sorted(i.kind for i in issues)
    assert kinds == [
        "duplicate_landmark_unlabeled",
        "missing_h1",
        "no_main_landmark",
        "unnamed_button",
        "unnamed_link",
    ]


def test_heading_rules() -> None:
    snap = '- heading "A" [level=1]\n- heading "B" [level=3]\n- heading "C" [level=2]\n'
    _, _, issues = analyze(parse_aria_snapshot(snap), settings=_settings())
    skipped = [i for i in issues if i.kind == "skipped_heading_level"]
    assert [i.name for i in skipped] == ["B"]  # going back up (3 -> 2) is fine
    assert skipped[0].confidence == "best_practice" and skipped[0].wcag_sc == []


def test_generic_link_text_is_candidate_and_case_insensitive() -> None:
    snap = '- link "Click HERE!"\n- link "Read more"\n- link "Annual report 2026"\n'
    _, _, issues = analyze(parse_aria_snapshot(snap), settings=_settings())
    generic = [i for i in issues if i.kind == "generic_link_text"]
    assert [i.name for i in generic] == ["Click HERE!", "Read more"]
    assert all(i.confidence == "candidate" and i.wcag_sc == ["2.4.4"] for i in generic)


def test_empty_snapshot() -> None:
    assert parse_aria_snapshot("") == []


# ---- fixtures in Chromium -------------------------------------------------------------


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def aria_results(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> dict[str, AriaSnapshotResult]:
    results: dict[str, AriaSnapshotResult] = {}
    for page in load_expected().pages:
        url = f"{fixture_base_url}/{page}"
        async with open_page(url, browser=browser, settings=tool_settings) as session:
            results[page] = await aria_snapshot(session.page, settings=tool_settings)
    return results


def _hits(result: AriaSnapshotResult, rule: str, name: str | None) -> list[AriaIssue]:
    return [
        i
        for i in result.issues
        if i.kind == rule and (name is None or (i.name or "").lower() == name.lower())
    ]


@pytest.mark.browser
@pytest.mark.parametrize(("page", "issue"), cases("aria"), ids=[i.id for _, i in cases("aria")])
async def test_seeded_issue_detected(
    aria_results: dict[str, AriaSnapshotResult], page: str, issue: ExpectedIssue
) -> None:
    hits = _hits(aria_results[page], issue.rule, issue.name)
    found = [(i.kind, i.name) for i in aria_results[page].issues]
    assert len(hits) >= issue.count, f"{issue.id}: expected {issue.count}x; got {found}"
    assert all(h.wcag_sc == issue.wcag_sc for h in hits)


@pytest.mark.browser
@pytest.mark.parametrize(
    ("page", "control"),
    negative_cases("aria"),
    ids=[f"{p}:{c.rule}:{c.name}" for p, c in negative_cases("aria")],
)
async def test_negative_control_not_flagged(
    aria_results: dict[str, AriaSnapshotResult], page: str, control: MustNotFlag
) -> None:
    assert not _hits(aria_results[page], control.rule, control.name), control.reason


@pytest.mark.browser
async def test_well_structured_pages_have_no_structure_issues(
    aria_results: dict[str, AriaSnapshotResult],
) -> None:
    for page in ("02-contrast.html", "03-focus-trap-modal.html", "04-div-button-images.html"):
        assert aria_results[page].issues == [], page


# ---- placeholder-only labels (DOM check) -----------------------------------------------

PLACEHOLDER_HTML = """
<main><h1>Form</h1>
<input id="only" placeholder="Email">
<label for="forlab">Name</label><input id="forlab" placeholder="Jane Doe">
<label>City <input id="wrapped" placeholder="Paris"></label>
<input id="arialab" aria-label="Postcode" placeholder="12345">
<span id="lbl">Phone</span><input id="labelledby" aria-labelledby="lbl" placeholder="555">
<input id="dangling" aria-labelledby="missing" placeholder="Code">
<input id="blank-aria" aria-label="  " placeholder="Coupon">
<textarea id="ta" placeholder="Your message"></textarea>
<input id="hidden-type" type="hidden" placeholder="x">
<input id="submit" type="submit" placeholder="x">
<input id="no-ph">
<div aria-hidden="true"><input id="aria-hidden" placeholder="Secret"></div>
</main>
"""


@pytest.mark.browser
async def test_placeholder_only_labels(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> None:
    async with open_page(
        f"{fixture_base_url}/01-form-labels.html", browser=browser, settings=tool_settings
    ) as session:
        await session.page.set_content(PLACEHOLDER_HTML)
        result = await aria_snapshot(session.page, settings=tool_settings)
    flagged = {i.selector or "": i for i in result.issues if i.kind == "placeholder_as_label"}
    assert sorted(flagged) == ["#blank-aria", "#dangling", "#only", "#ta"]
    only = flagged["#only"]
    assert only.wcag_sc == ["3.3.2"] and only.confidence == "candidate" and only.name == "Email"


@pytest.mark.browser
async def test_fixture01_placeholder_found_without_llm(
    aria_results: dict[str, AriaSnapshotResult],
) -> None:
    hits = [
        i for i in aria_results["01-form-labels.html"].issues if i.kind == "placeholder_as_label"
    ]
    assert [(i.selector, i.name) for i in hits] == [("#phone", "Phone number")]
