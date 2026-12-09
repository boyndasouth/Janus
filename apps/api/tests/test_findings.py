"""Per-finding outcomes: planning (untargeted), verification (targeted) and settling."""

from __future__ import annotations

from typing import Any

from janus.agents.fixability import ALT_NEEDS_VISION, plan_cluster
from janus.flows.remediate import open_findings, outcome_of, worst
from janus.models.evidence import EvidenceItem
from janus.models.remediation import (
    Attempt,
    CheckResult,
    FindingOutcome,
    FixProposal,
    Verification,
)
from janus.tools.verify import finding_outcomes
from tests.test_fix_rules import cluster, ev


def _by_id(found: list[FindingOutcome]) -> dict[str, tuple[str, str]]:
    return {f.evidence_id: (f.status, f.reason) for f in found}


# ---- planning ---------------------------------------------------------------------------


def test_plan_records_why_each_finding_is_not_targeted() -> None:
    items = {
        e.id: e
        for e in [
            ev("axe:p0:label", "axe", "label", ["#email"]),
            ev("axe:p0:label-title-only", "axe", "label-title-only", ["#guests"]),
            ev("kb:p0:0", "keyboard", "focus_trap", ["#dlg"]),
            ev("axe:p0:image-alt", "axe", "image-alt", ["#no-alt"]),
            ev("aria:p0:1", "aria", "unnamed_form_control", []),
            ev("aria:p0:2", "aria", "aria_misuse", []),
            ev("axe:p2:label", "axe", "label", ["#z"], page=2),
        ]
    }
    plan = plan_cluster(cluster(ids=tuple(items)), items, alt_values={}, max_pages=1)
    assert plan.evidence_ids == ["axe:p0:label"]
    left = {f.evidence_id: f for f in plan.untargeted}
    assert set(left) == set(items) - {"axe:p0:label"}
    assert (left["axe:p0:label-title-only"].status, left["axe:p0:label-title-only"].reason) == (
        "not_attempted", "no automatic fix yet",
    )  # fmt: skip
    assert left["kb:p0:0"].status == "needs_human"
    assert (left["axe:p0:image-alt"].status, left["axe:p0:image-alt"].reason) == (
        "needs_human", ALT_NEEDS_VISION,
    )  # fmt: skip
    covered = left["aria:p0:1"]
    assert covered.status == "not_attempted" and covered.covered_by == ["label", "select-name"]
    assert left["aria:p0:2"].status == "needs_human"
    beyond = left["axe:p2:label"]
    assert beyond.status == "not_attempted" and "beyond the fix limit" in beyond.reason
    # every open one, but not the duplicate that axe's label finding covers
    assert {f.evidence_id for f in open_findings(plan)} == set(left) - {"aria:p0:1"}


# ---- verification -------------------------------------------------------------------------


def _check(check: str, *, determinate: bool = True, detail: str = "") -> CheckResult:
    return CheckResult(
        page_index=0, check=check, before=1, after=0, determinate=determinate, detail=detail
    )


def test_each_finding_is_judged_by_its_own_check() -> None:
    label = ev("axe:p0:label", "axe", "label", ["#a"])
    focus = ev("kb:p0:0", "keyboard", "invisible_focus", ["#b"])
    judged = ev("aria:p0:j0", "aria", "ambiguous_link_text", ["#c"])
    out = finding_outcomes(
        [label, focus, judged],
        "needs_human",
        ["..."],
        [_check("axe:label"), _check("keyboard:invisible_focus", determinate=False, detail="?")],
    )
    got = _by_id(out)
    assert got["axe:p0:label"][0] == "verified"
    assert got["kb:p0:0"] == ("needs_human", "keyboard:invisible_focus: ?")
    assert got["aria:p0:j0"][0] == "needs_human"
    assert "judgment" in got["aria:p0:j0"][1]


def test_a_rejected_patch_rejects_every_finding() -> None:
    label = ev("axe:p0:label", "axe", "label", ["#a"])
    button = ev("axe:p0:button-name", "axe", "button-name", ["#b"])
    out = finding_outcomes([label, button], "rejected", ["new violation"], [_check("axe:label")])
    assert {f.status for f in out} == {"rejected"}
    assert all(f.reason == "new violation" for f in out)


def test_vision_alt_on_the_page_leaves_every_finding_to_a_person() -> None:
    """A link named by Vision's alt text passes link-name, but the name is unchecked text."""
    link = ev("axe:p0:link-name", "axe", "link-name", ["#lake-link"])
    alt = ev("vis:p0:0", "vision", "alt_missing", ["#lake-link > img"])
    out = finding_outcomes([link, alt], "needs_human", ["..."], [_check("axe:link-name")])
    assert {f.status for f in out} == {"needs_human"}


# ---- settling ------------------------------------------------------------------------------


def _proposal() -> FixProposal:
    return FixProposal(
        id="c1-a1", cluster_id="c1", attempt=1, patch_type="attr", rationale="r", wcag_sc=[]
    )


def _settled(
    items: dict[str, EvidenceItem], verification: Verification | None, **kw: Any
) -> list[FindingOutcome]:
    plan = plan_cluster(cluster(ids=tuple(items)), items, alt_values={}, max_pages=2)
    if verification is not None:
        plan.attempts.append(Attempt(proposal=_proposal(), verification=verification))
    return outcome_of(plan.model_copy(update=kw), items)


def _verified(*ids: str) -> Verification:
    return Verification(
        status="verified",
        reason="ok",
        findings=[
            FindingOutcome(evidence_id=i, kind=i.split(":")[-1], page_index=0, status="verified")
            for i in ids
        ],
    )


def test_a_covered_duplicate_takes_the_outcome_of_the_axe_finding() -> None:
    items = {
        "axe:p0:label": ev("axe:p0:label", "axe", "label", ["#email"]),
        "aria:p0:1": ev("aria:p0:1", "aria", "unnamed_form_control", []),
    }
    got = _by_id(_settled(items, _verified("axe:p0:label"), status="verified"))
    assert got["axe:p0:label"][0] == "verified"
    assert got["aria:p0:1"][0] == "verified"
    assert "same problem as the axe label, select-name finding" in got["aria:p0:1"][1]


def test_unnamed_duplicate_landmarks_are_covered_by_axe_landmark_unique() -> None:
    """Fixture 20: the accessibility tree reports two unnamed navigation landmarks with no
    selector; axe's landmark-unique reports the same per element."""
    items = {
        "axe:p0:landmark-unique": ev("axe:p0:landmark-unique", "axe", "landmark-unique", ["#nav"]),
        "aria:p0:2": ev("aria:p0:2", "aria", "duplicate_landmark_unlabeled", []),
    }
    got = _by_id(_settled(items, _verified("axe:p0:landmark-unique"), status="verified"))
    assert got["aria:p0:2"][0] == "verified"
    assert "same problem as the axe landmark-unique finding" in got["aria:p0:2"][1]


def test_open_findings_stay_open_and_a_failed_reaudit_withdraws_verified() -> None:
    items = {
        "axe:p0:label": ev("axe:p0:label", "axe", "label", ["#veg"]),
        "axe:p0:label-title-only": ev(
            "axe:p0:label-title-only", "axe", "label-title-only", ["#guests"]
        ),
    }
    got = _by_id(_settled(items, _verified("axe:p0:label"), status="partly_fixed"))
    assert got == {
        "axe:p0:label": ("verified", ""),
        "axe:p0:label-title-only": ("not_attempted", "no automatic fix yet"),
    }
    downgraded = _by_id(
        _settled(
            items, _verified("axe:p0:label"),
            status="needs_human", reason="verified alone, but …", combined_ok=False,
        )
    )  # fmt: skip
    assert downgraded["axe:p0:label"] == ("needs_human", "verified alone, but …")


def test_targeted_findings_without_a_verification_follow_the_issue() -> None:
    items = {"axe:p0:label": ev("axe:p0:label", "axe", "label", ["#a"])}
    stopped = _settled(items, None, status="not_attempted", reason="not attempted: budget")
    assert _by_id(stopped)["axe:p0:label"] == ("not_attempted", "not attempted: budget")
    declined = _settled(items, None, status="needs_human", reason="Fix Author: no safe fix")
    assert _by_id(declined)["axe:p0:label"] == ("needs_human", "Fix Author: no safe fix")
    unchecked = _settled(items, Verification(status="verified", reason="ok"), status="verified")
    assert _by_id(unchecked)["axe:p0:label"] == ("needs_human", "not re-checked on its page")


def test_worst() -> None:
    assert worst(["verified", "not_attempted"]) == "not_attempted"
    assert worst(["verified", "needs_human", "not_attempted"]) == "needs_human"
    assert worst(["verified", "rejected"]) == "rejected"
    assert worst(["verified"]) == "verified"
