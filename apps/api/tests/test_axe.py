"""run_axe against the seeded fixtures (needs Chromium: run in the Docker image)."""

from __future__ import annotations

import pytest
import pytest_asyncio
from playwright.async_api import Browser

from janus.core.config import Settings
from janus.models.axe import AxeFinding, AxeResult
from janus.tools.axe import run_axe_url, wcag_sc_from_tags
from tests.expected import ExpectedIssue, MustNotFlag, cases, load_expected, negative_cases

pytestmark = pytest.mark.browser


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def axe_results(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> dict[str, AxeResult]:
    return {
        page: await run_axe_url(
            f"{fixture_base_url}/{page}", browser=browser, settings=tool_settings
        )
        for page in load_expected().pages
    }


def _hits(
    result: AxeResult, rule: str, selector: str | None, *, review: bool = False
) -> list[AxeFinding]:
    findings = result.violations + (result.incomplete if review else [])
    return [
        v
        for v in findings
        if v.rule_id == rule and (selector is None or any(selector in n.target for n in v.nodes))
    ]


@pytest.mark.parametrize(("page", "issue"), cases("axe"), ids=[i.id for _, i in cases("axe")])
async def test_seeded_issue_detected(
    axe_results: dict[str, AxeResult], page: str, issue: ExpectedIssue
) -> None:
    hits = _hits(axe_results[page], issue.rule, issue.selector, review=issue.review)
    found = {v.rule_id: [n.target for n in v.nodes] for v in axe_results[page].violations}
    assert hits, f"{issue.id}: expected axe '{issue.rule}' on {issue.selector}; got {found}"
    assert hits[0].wcag_sc == issue.wcag_sc
    assert hits[0].best_practice is (issue.wcag_sc == [])


def test_review_seeds_are_not_reported_as_plain_violations_only_by_accident() -> None:
    """`review: true` is for rules axe can only report as needs review on these pages."""
    review = {i.id for _, i in cases("axe") if i.review}
    assert review == {
        "f15-autoplay-audio",
        "f15-video-no-captions",
        "f17-multiple-labels",
        "f19-duplicate-id-aria",
    }


async def test_axe_coverage_notes_are_not_findings(axe_results: dict[str, AxeResult]) -> None:
    """Fixture 20 has iframes: axe says "frames should be tested", a note on its own coverage."""
    rules = {f.rule_id for f in axe_results["20-frames-landmarks.html"].incomplete}
    assert "frame-tested" not in rules


@pytest.mark.parametrize(
    ("page", "control"),
    negative_cases("axe"),
    ids=[f"{p}:{c.rule}:{c.selector}" for p, c in negative_cases("axe")],
)
async def test_negative_control_not_flagged(
    axe_results: dict[str, AxeResult], page: str, control: MustNotFlag
) -> None:
    assert not _hits(axe_results[page], control.rule, control.selector), control.reason


async def test_result_metadata(axe_results: dict[str, AxeResult]) -> None:
    result = axe_results["01-form-labels.html"]
    assert result.axe_version == "4.14.1"
    assert result.passes_count > 0
    assert result.url.endswith("/01-form-labels.html")


@pytest.mark.parametrize(
    ("tags", "expected"),
    [
        (["wcag2a", "wcag143"], ["1.4.3"]),
        (["wcag21aa", "wcag1410", "wcag111"], ["1.1.1", "1.4.10"]),
        (["best-practice", "cat.semantics"], []),
        (["wcag412", "wcag131", "wcag412"], ["1.3.1", "4.1.2"]),
    ],
)
def test_wcag_sc_from_tags(tags: list[str], expected: list[str]) -> None:
    assert wcag_sc_from_tags(tags) == expected
