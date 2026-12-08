"""Eval metrics (janus/evaluation.py) on constructed scans; expected.yaml completeness."""

from __future__ import annotations

import json
from typing import Any

from janus.agents.fixability import RETRY_ON_DECLINE
from janus.evaluation import (
    Incidental,
    Negative,
    PageExpectation,
    Seed,
    load_expected,
    matches,
    scan_metrics,
    summarize,
)
from janus.models.remediation import FinalAudit
from tests.expected import fixtures_dir
from tests.expected import load_expected as load_typed
from tests.test_report import button_id, ev, label_id, scan_state


def expectation() -> PageExpectation:
    return PageExpectation(
        issues=[
            Seed(id="s-label", detector="axe", rule="label", selector="#email",
                 fix={"expect": "verified", "reason": "r"}),
            Seed(id="s-button", detector="axe", rule="button-name", selector="#send",
                 fix={"expect": "verified", "reason": "r"}),
            Seed(id="s-contrast", detector="axe", rule="color-contrast", selector="#low"),
            Seed(id="s-missing", detector="keyboard", rule="focus_trap", selector="#dlg",
                 fix={"expect": "needs_human", "reason": "r"}),
        ],
        must_not_flag=[Negative(detector="axe", rule="label", selector="#email")],
    )  # fmt: skip


def test_every_seed_has_a_fix_expectation() -> None:
    for page, spec in load_typed().pages.items():
        for issue in spec.issues:
            assert issue.fix is not None, f"{page}: {issue.id}"
    assert set(load_expected(fixtures_dir() / "expected.yaml")) == set(load_typed().pages)


def test_matches() -> None:
    item = ev("axe:p0:label", "label", "#email")
    assert matches(Seed(id="x", detector="axe", rule="label", selector="#email"), item)
    assert matches(Seed(id="x", detector="axe", rule="label"), item)
    assert not matches(Seed(id="x", detector="axe", rule="label", selector="#name"), item)
    assert not matches(Seed(id="x", detector="aria", rule="label"), item)


def test_matches_by_accessible_name() -> None:
    from tests.test_report import ev as base_ev

    item = base_ev("aria:p0:1", "generic_link_text", "#a").model_copy(
        update={"source": "aria", "detail": 'Vague link. (name: "Click here")'}
    )
    neg = Negative(detector="aria", rule="generic_link_text", name="park opening hours")
    assert not matches(neg, item)  # a different link
    assert matches(Seed(id="x", detector="aria", rule="generic_link_text", name="click here"), item)


def test_scan_metrics() -> None:
    state = scan_state()
    metrics = scan_metrics("p.html", state, expectation(), "plain text")
    seeds = {s.seed: s for s in metrics.seeds}
    assert (seeds["s-label"].outcome, seeds["s-label"].ok) == ("verified", True)
    assert (seeds["s-button"].outcome, seeds["s-button"].ok) == ("needs_human", False)
    assert seeds["s-contrast"].outcome == "open" and seeds["s-contrast"].ok is None
    assert not seeds["s-missing"].detected and seeds["s-missing"].outcome == "not_detected"
    assert (metrics.attempted, metrics.verified, metrics.ever_verified) == (1, 1, 1)
    assert (metrics.attempted_verifiable, metrics.verified_verifiable) == (1, 1)
    assert metrics.false_verified == 0  # the re-audit evidence is empty for the target
    assert metrics.false_positives == 1 and metrics.honesty_violations == []


def test_false_verify_and_honesty() -> None:
    state = scan_state()
    label = label_id(state)
    # the re-audit still finds the label problem on the fixed target
    state.final_audit = FinalAudit(ran=True, pages=[0], evidence={0: [ev("axe:p0:label", "label",
                                                                     "#email")]})  # fmt: skip
    metrics = scan_metrics("p.html", state, expectation(), "the form is now non-compliant")
    assert metrics.false_verified == 1
    assert metrics.honesty_violations == ["compliant"]
    downgraded = scan_state()
    item = downgraded.remediation[label]
    item.combined_ok = False
    item.status = "needs_human"
    assert scan_metrics("p.html", downgraded, expectation(), "").false_verified == 1


def test_alt_text_is_excluded_from_the_verifiable_rate() -> None:
    from janus.models.remediation import Attempt, FixProposal, RemediationItem

    state = scan_state()
    alt = ev("axe:p0:image-alt", "image-alt", "#logo")
    state.pages[0].evidence.append(alt)
    proposal = FixProposal(id="cx-a1", cluster_id="cx", attempt=1, patch_type="attr",
                           rationale="r", wcag_sc=[])  # fmt: skip
    state.remediation["cx"] = RemediationItem(
        cluster_id="cx", status="needs_human", evidence_ids=[alt.id],
        attempts=[Attempt(proposal=proposal)],
    )  # fmt: skip
    m = scan_metrics("p.html", state, expectation(), "")
    assert (m.attempted, m.verified) == (2, 1)
    assert (m.attempted_verifiable, m.verified_verifiable) == (1, 1)
    summary = summarize([m])
    assert summary["fix_verified_rate"] == 0.5
    assert summary["fix_verified_rate_verifiable"] == 1.0


def test_summarize() -> None:
    good = scan_metrics("a", scan_state(), expectation(), "")
    summary = summarize([good, good])
    assert summary["fix_verified_rate"] == 1.0
    assert summary["fix_verified_rate_verifiable"] == 1.0
    assert summary["fix_verified_target"] == 0.7 and summary["meets_fix_verified_target"]
    assert summary["false_verify_rate"] == 0.0
    assert summary["honesty_violations"] == 0
    assert summary["expectation_match"] == 0.333  # 2 of 6 graded seeds as expected
    assert summary["detection_recall"] == 0.75
    assert summarize([])["fix_verified_rate"] is None


def test_detection_precision_counts_seeded_and_incidental_findings() -> None:
    state = scan_state()  # findings: label #email, button-name #send, color-contrast #low
    m = scan_metrics("p.html", state, expectation(), "")
    # label #email matches a seed but also a must_not_flag control: a false positive
    assert (m.findings, m.findings_correct) == (3, 2)

    state.pages[0].evidence.append(ev("axe:p0:region", "region", "body"))
    extra = expectation()
    assert scan_metrics("p.html", state, extra, "").findings_correct == 2  # unexplained: wrong
    extra.incidental.append(
        Incidental(detector="axe", rule="region", reason="the fixture has no landmarks")
    )
    m = scan_metrics("p.html", state, extra, "")
    assert (m.findings, m.findings_correct) == (4, 3)
    assert summarize([m])["detection_precision"] == 0.75


def test_unlabeled_pages_have_no_detection_metrics() -> None:
    m = scan_metrics("site/index.html", scan_state(), None, "")
    assert not m.labeled and (m.findings, m.findings_correct, m.seeds) == (0, 0, [])
    labeled = scan_metrics("p.html", scan_state(), expectation(), "")
    summary = summarize([labeled, m])
    assert summary["detection_precision"] == 0.667  # the site's findings are not counted
    assert summary["attempted"] == 2  # but its fixes are


def test_median_page_seconds() -> None:
    a = scan_metrics("a", scan_state(), expectation(), "")
    runs = [a.model_copy(update={"seconds": s}) for s in (10.0, 30.0, 20.0)]
    assert summarize(runs)["median_page_seconds"] == 20.0
    assert summarize([])["median_page_seconds"] is None


def test_retry_on_decline_kinds_each_have_a_verified_fix_on_a_fixture() -> None:
    """The decline retry only covers kinds a fixture shows the Fix Author can fix and the
    Verifier can verify: an `expect: verified` seed that really verified in the last full eval
    (evals/results/latest.json), so the list can't drift into guesses. `region` fails this
    (f05-no-main-region ends needs_human) and is not in the list."""
    rule_of = {
        issue.id: issue.rule
        for spec in load_typed().pages.values()
        for issue in spec.issues
        if issue.fix is not None and issue.fix.expect == "verified"
    }
    latest = json.loads((fixtures_dir().parent / "evals" / "results" / "latest.json").read_text())
    verified = {
        rule_of[seed["seed"]]
        for page in latest["pages"]
        for seed in page["seeds"]
        if seed["seed"] in rule_of and seed["outcome"] == "verified"
    }
    assert RETRY_ON_DECLINE <= verified, sorted(RETRY_ON_DECLINE - verified)


def _dup(rule: str, selector: str) -> Seed:
    """A second report of a seeded problem, expected `not_attempted` on its own."""
    return Seed(id="s-dup", detector="axe", rule=rule, selector=selector,
                fix={"expect": "not_attempted", "same_as": "s-label", "reason": "r"})  # fmt: skip


def _graded(state: Any, dup: Seed) -> tuple[Any, dict[str, Any]]:
    spec = expectation()
    spec.issues = [spec.issues[0], dup]
    metrics = scan_metrics("p.html", state, spec, "")
    return {s.seed: s for s in metrics.seeds}["s-dup"], summarize([metrics])


def test_duplicate_seed_merged_into_the_same_issue_takes_its_outcome() -> None:
    dup, summary = _graded(scan_state(), _dup("label", "#email"))  # lands in the label issue
    assert (dup.outcome, dup.ok, dup.ok_strict, dup.same_as) == ("verified", True, False, "s-label")
    assert summary["expectation_match"] == 1.0
    assert summary["expectation_match_without_same_as"] == 0.5  # the grading change, apart


def test_duplicate_seed_with_the_same_outcome_in_another_issue_is_not_ok() -> None:
    state = scan_state()
    button = state.remediation[button_id(state)]
    button.status = "verified"  # same outcome as s-label, but not merged with it
    dup, _ = _graded(state, _dup("button-name", "#send"))
    assert (dup.outcome, dup.ok, dup.ok_strict) == ("verified", False, False)


def test_duplicate_seed_left_on_its_own_is_graded_as_written() -> None:
    state = scan_state()
    button = state.remediation[button_id(state)]
    button.status = "not_attempted"
    dup, _ = _graded(state, _dup("button-name", "#send"))
    assert (dup.outcome, dup.ok, dup.ok_strict) == ("not_attempted", True, True)


def test_same_as_names_a_seed_on_the_same_page() -> None:
    for page, spec in load_typed().pages.items():
        ids = {i.id for i in spec.issues}
        for issue in spec.issues:
            if issue.fix and issue.fix.same_as:
                assert issue.fix.same_as in ids and issue.fix.same_as != issue.id, (page, issue.id)


def test_decline_retries_are_counted_per_kind() -> None:
    state = scan_state()
    label = state.remediation[label_id(state)]
    label.decline_retry = True  # verified after the retry
    button = state.remediation[button_id(state)]
    button.decline_retry, button.status = True, "needs_human"
    metrics = scan_metrics("p.html", state, expectation(), "")
    assert [(d.kinds, d.status) for d in metrics.decline_retries] == [
        (["label"], "verified"), (button.kinds, "needs_human"),
    ]  # fmt: skip
    summary = summarize([metrics])["decline_retries"]
    assert summary["label"] == {"retried": 1, "verified": 1}


def _found(eid: str, kind: str, status: str) -> Any:
    from janus.models.remediation import FindingOutcome

    return FindingOutcome(evidence_id=eid, kind=kind, page_index=0, status=status)  # pyright: ignore[reportArgumentType]


def test_seed_is_graded_by_its_own_finding_and_by_its_issue() -> None:
    state = scan_state()
    item = state.remediation[label_id(state)]
    item.status = "partly_fixed"
    item.findings = [_found("axe:p0:label", "label", "verified")]
    m = scan_metrics("p.html", state, expectation(), "")
    label = {s.seed: s for s in m.seeds}["s-label"]
    assert (label.outcome, label.ok) == ("verified", True)
    assert (label.outcome_issue_level, label.ok_issue_level) == ("needs_human", False)
    assert m.partly_fixed == 1
    summary = summarize([m])
    assert summary["expectation_match"] == 0.333  # as in test_summarize: label still ok
    assert summary["expectation_match_issue_level"] == 0.0
    assert summary["partly_fixed_issues"] == 1


def test_a_seed_matching_several_findings_takes_the_worst_unless_all_verified() -> None:
    state = scan_state()
    state.pages[0].evidence.append(ev("axe:p0:label2", "label", "#email"))
    item = state.remediation[label_id(state)]
    item.findings = [
        _found("axe:p0:label", "label", "verified"),
        _found("axe:p0:label2", "label", "rejected"),
    ]
    seeds = {s.seed: s for s in scan_metrics("p.html", state, expectation(), "").seeds}
    assert seeds["s-label"].outcome == "needs_human"  # rejected counts as needs_human
    item.findings[1] = _found("axe:p0:label2", "label", "verified")
    seeds = {s.seed: s for s in scan_metrics("p.html", state, expectation(), "").seeds}
    assert seeds["s-label"].outcome == "verified"
    item.findings[1] = _found("axe:p0:label2", "label", "not_attempted")
    seeds = {s.seed: s for s in scan_metrics("p.html", state, expectation(), "").seeds}
    assert seeds["s-label"].outcome == "not_attempted"


def test_finding_verified_rate_counts_targeted_findings_of_attempted_issues() -> None:
    state = scan_state()
    item = state.remediation[label_id(state)]
    item.findings = [
        _found("axe:p0:label", "label", "verified"),
        _found("x:untargeted", "label-title-only", "not_attempted"),  # not targeted: not counted
    ]
    m = scan_metrics("p.html", state, expectation(), "")
    assert (m.targeted_findings, m.verified_findings) == (1, 1)
    assert summarize([m])["finding_verified_rate"] == 1.0


def test_five_page_estimate_uses_the_median_cost_per_audited_page() -> None:
    one = scan_metrics("a", scan_state(), expectation(), "")
    costs = [(1000, 2.0, 1), (3000, 4.0, 2), (9000, 30.0, 1)]  # per page: 1000, 1500, 9000
    runs = [
        one.model_copy(update={"tokens": t, "seconds": s, "pages_audited": n}) for t, s, n in costs
    ]
    summary = summarize(runs)
    assert summary["est_tokens_per_5_page_scan"] == 7500
    assert summary["est_seconds_per_5_page_scan"] == 10.0  # median per page 2.0
    assert summarize([])["est_tokens_per_5_page_scan"] is None
