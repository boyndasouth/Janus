"""Honesty rules, the automated-check score and the manual checklist (no browser, no LLM)."""

from __future__ import annotations

import pytest

from janus.agents.checklist import load_checklist, manual_checklist
from janus.agents.scoring import SCORE_METHOD, page_score, penalties, site_score
from janus.core.honesty import (
    HonestyError,
    allowed_numbers,
    assert_honest,
    find_banned,
    neutralize,
    number_tokens,
    strings_in,
    unsupported_numbers,
)
from janus.models.evidence import EvidenceItem
from janus.render import DISCLAIMER

# ---- banned phrases ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Your site is compliant.",
        "This page is now non-compliant",
        "noncompliant forms",
        "COMPLIANT",
        "The site is fully accessible",
        "fully-accessible design",
        "ADA certified",
        "ADA-certified",
        "ada  certified",
    ],
)
def test_banned_phrases_are_found(text: str) -> None:
    assert find_banned(text)


@pytest.mark.parametrize(
    "text",
    [
        "Janus doesn't certify conformance.",
        "Compliance with the ADA is a legal question.",
        "The form is accessible by keyboard after the fix.",
        "fully tested by keyboard",
        "1 issue is partly fixed: the fix was re-tested for some findings, "
        "and the rest need a person.",
        "partly fixed; still open: label-title-only: no automatic fix yet",
    ],
)
def test_allowed_wording(text: str) -> None:
    assert find_banned(text) == []


URL = "https://example.com/ada-compliant-guide"


def test_identifiers_are_not_claims_but_prose_is_checked() -> None:
    assert find_banned(URL) == []
    assert find_banned(f"Automated checks on {URL} found 3 issues.") == []
    assert find_banned("The form #ada-compliant-form has no label.") == []
    assert find_banned(f"The page {URL} is fully accessible.") == ["fully accessible"]
    assert find_banned(f"Compliant: see {URL}") == ["Compliant"]
    assert_honest([URL, f"Audited {URL}", "Target #fully-accessible-nav"])
    with pytest.raises(HonestyError, match="compliant"):
        assert_honest([f"{URL} is compliant"])
    assert neutralize(f"Make it compliant at {URL}") == f"Make it [wording removed] at {URL}"


def test_assert_honest_and_neutralize() -> None:
    assert_honest(["fine", "also fine"])
    with pytest.raises(HonestyError, match="non-compliant"):
        assert_honest(["ok", "page is non-compliant"])
    assert neutralize("Make forms compliant now") == "Make forms [wording removed] now"
    assert find_banned("x", ["custom phrase"]) == []
    assert find_banned("a Custom-Phrase here", ["custom phrase"]) == ["Custom-Phrase"]


def test_strings_in() -> None:
    assert strings_in({"a": "x", "b": [{"c": "y"}, 3, None], "d": ("z",)}) == ["x", "y", "z"]


# ---- code-written text never contains a banned phrase -----------------------------------


def test_code_written_text_is_honest() -> None:
    texts = [DISCLAIMER, SCORE_METHOD]
    texts += [s for item in load_checklist() for s in strings_in(item)]
    assert_honest(texts)


# ---- numbers ------------------------------------------------------------------------------

ALLOWED = allowed_numbers([3, 8, 2, 54, 81, 1], ["axe: 2.81:1 contrast"])


@pytest.mark.parametrize(
    "text",
    [
        "3 of 8 issues on 2 pages have a fix verified in a browser [c1, c3].",
        "Checked against WCAG 2.1 Level AA, SC 1.4.3 and 4.1.2.",
        "WCAG 2.0, 2.1 and 2.2 all include success criterion 2.4.7.",
        "The automated-check score rose from 54 to 81.",
        "Text on the services page measured 2.81:1 contrast [axe:p0:color-contrast].",
        "The h1 is followed by an h4 on page p0 (#skipped).",
        "Fix [c12-a2] wraps the input in a label.",
        "Level A and AA failures remain.",
        "Labels are required by SC 3.3.2.",
        "This follows WCAG 2.2.",
        "The page http://fixtures:8080/01-form-labels.html was audited.",
    ],
)
def test_supported_numbers(text: str) -> None:
    assert unsupported_numbers(text, ALLOWED) == []


@pytest.mark.parametrize(
    ("text", "bad"),
    [
        ("The score rose from 54 to 95.", ["95"]),
        ("12 issues were found.", ["12"]),
        ("About 90% of problems are fixed.", ["90"]),
        ("Contrast is now 4.5:1.", ["4.5"]),
    ],
)
def test_unsupported_numbers(text: str, bad: list[str]) -> None:
    assert unsupported_numbers(text, ALLOWED) == bad


def test_number_tokens_normalize() -> None:
    assert number_tokens("1,200 pages and 3.50 points") == ["1200", "3.5"]
    assert allowed_numbers([2.0, 7, "x"]) == {"2", "7"}


# ---- scoring ------------------------------------------------------------------------------


def ev(
    eid: str, source: str, kind: str, impact: str = "serious", confidence: str = "violation"
) -> EvidenceItem:
    return EvidenceItem(
        id=eid, source=source, page_index=0, page_url="u", kind=kind, wcag_sc=[],  # pyright: ignore[reportArgumentType]
        confidence=confidence, impact=impact, selectors=[], instances=1, detail="d",  # pyright: ignore[reportArgumentType]
    )  # fmt: skip


def test_page_score() -> None:
    assert page_score([]) == 100
    items = [
        ev("axe:p0:label", "axe", "label", "critical"),  # 15
        ev("kb:p0:0", "keyboard", "invisible_focus"),  # 8 (counted once per kind)
        ev("kb:p0:1", "keyboard", "invisible_focus"),
        ev("aria:p0:0", "aria", "generic_link_text", "moderate", "candidate"),  # 2
        ev("axe:p0:region", "axe", "region", "moderate", "best_practice"),  # 1
        ev("vis:p0:0", "vision", "alt_not_descriptive"),  # not scored
        ev("aria:p0:j0", "aria", "ambiguous_link_text"),  # judgment: not scored
    ]
    assert penalties(items) == {
        ("axe", "label"): 15,
        ("keyboard", "invisible_focus"): 8,
        ("aria", "generic_link_text"): 2,
        ("axe", "region"): 1,
    }
    assert page_score(items) == 74
    assert page_score([ev(f"axe:p0:r{n}", "axe", f"r{n}", "critical") for n in range(9)]) == 0


def test_site_score() -> None:
    assert site_score([]) is None
    assert site_score([[], [ev("axe:p1:label", "axe", "label", "critical")]]) == 92


# ---- checklist ----------------------------------------------------------------------------


def test_checklist_always_and_triggers() -> None:
    base = manual_checklist(images_found=False, signals=set())
    ids = [i.id for i in base]
    assert "captions" in ids and "reading_order" in ids
    assert "alt_accuracy" not in ids and "wording" not in ids
    assert all(i.triggered_by == [] for i in base)
    more = manual_checklist(images_found=True, signals={"wording_review"})
    by_id = {i.id: i for i in more}
    assert by_id["alt_accuracy"].triggered_by == ["images found"]
    assert by_id["wording"].triggered_by == ["wording_review"]
    assert all("  " not in i.why for i in more)
