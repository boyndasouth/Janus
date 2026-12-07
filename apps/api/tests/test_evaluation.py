"""Eval metrics (janus/evaluation.py) on constructed scans; expected.yaml completeness."""

from __future__ import annotations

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
from tests.test_report import ev, label_id, scan_state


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
    Verifier can verify, so the list can't drift into guesses."""
    verified = {
        issue.rule
        for spec in load_typed().pages.values()
        for issue in spec.issues
        if issue.fix is not None and issue.fix.expect == "verified"
    }
    assert RETRY_ON_DECLINE <= verified, sorted(RETRY_ON_DECLINE - verified)
