"""Report building, the Reporter's validators and the honesty gate (no browser, no LLM)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from curbcut.agents.clustering import baseline_clusters, finalize_triage
from curbcut.agents.report import (
    AI_BANNER,
    DISCLAIMER,
    assemble,
    assert_report_honest,
    claim_lines,
    deterministic_report,
    facts,
    flagged_unchanged,
    render_facts,
    render_issues,
    report_texts,
)
from curbcut.core.honesty import HonestyError
from curbcut.models.evidence import EvidenceItem
from curbcut.models.remediation import (
    Attempt,
    CheckResult,
    ClusterAfter,
    FinalAudit,
    FixProposal,
    PatchEdit,
    RemediationItem,
    Target,
    Verification,
)
from curbcut.models.report import CriticResult, CriticReview, CriticViolation, ReportDraft
from curbcut.models.scan import PageResult, ScanState


def ev(eid: str, kind: str, selector: str, impact: str = "critical", page: int = 0) -> Any:
    return EvidenceItem(
        id=eid, source="axe", page_index=page, page_url=f"https://example.gov/{page}",
        kind=kind, wcag_sc=["4.1.2"], confidence="violation", impact=impact,  # pyright: ignore[reportArgumentType]
        selectors=[selector], instances=2, detail=f"{kind} fails",
    )  # fmt: skip


def label_id(state: ScanState) -> str:
    return next(c.id for c in state.clusters if "axe:p0:label" in c.evidence_ids)


def button_id(state: ScanState) -> str:
    return next(c.id for c in state.clusters if "axe:p0:button-name" in c.evidence_ids)


def scan_state(**over: Any) -> ScanState:
    evidence = [
        ev("axe:p0:label", "label", "#email"),
        ev("axe:p0:button-name", "button-name", "#send"),
        ev("axe:p0:color-contrast", "color-contrast", "#low", "serious"),
    ]
    clusters = baseline_clusters(evidence)
    triaged = finalize_triage(None, clusters, top_n=2)
    label = next(c.id for c in clusters if "axe:p0:label" in c.evidence_ids)
    button = next(c.id for c in clusters if "axe:p0:button-name" in c.evidence_ids)
    proposal = FixProposal(
        id=f"{label}-a2", cluster_id=label, attempt=2, patch_type="html",
        edits=[PatchEdit(page_index=0, selector="#email", kind="html",
                         before_html='<input id="email">',
                         after_html='<label>Email <input id="email"></label>')],
        rationale="wrap", wcag_sc=["4.1.2"], wording_review=["E-mail address"],
    )  # fmt: skip
    verification = Verification(
        status="verified", reason="targeted findings are gone",
        checks=[CheckResult(page_index=0, check="axe:label", before=1, after=0)],
        violations_before=1, violations_after=0,
    )  # fmt: skip
    remediation = {
        label: RemediationItem(
            cluster_id=label, status="verified", kinds=["label"],
            targets=[Target(page_index=0, selector="#email")],
            evidence_ids=["axe:p0:label"],
            attempts=[Attempt(proposal=proposal, verification=verification)],
        ),
        button: RemediationItem(
            cluster_id=button, status="needs_human",
            reason="fix rejected 3 times; last: axe:button-name still fails",
        ),
    }  # fmt: skip
    pages = [
        PageResult(page_index=0, url="https://example.gov/0", evidence=evidence, images_found=2),
        PageResult(page_index=1, url="https://example.gov/1", status="not_audited",
                   not_audited_reason="page could not be loaded: TimeoutError"),
    ]  # fmt: skip
    values: dict[str, Any] = {
        "scan_id": "s1",
        "start_url": "https://example.gov/",
        "pages": pages,
        "clusters": clusters,
        "triaged": triaged,
        "remediation": remediation,
        "score_before": 54,
        "score_after": 81,
        "final_audit": FinalAudit(
            ran=True, pages=[0], clusters={label: ClusterAfter(before=2, after=0)}
        ),
    }
    return ScanState(**(values | over))


# ---- the deterministic report is honest in every variant -----------------------------------


@pytest.mark.parametrize(
    "over",
    [
        {},
        {"ai_unavailable": True, "ai_unavailable_reason": "AI analysis disabled for this scan"},
        {"partial_reason": "scan time budget exceeded"},
        {"remediation_stopped": "the LLM request budget for this scan is used up"},
        {"score_after": None, "final_audit": FinalAudit(ran=False, skipped_reason="no fixes")},
        {"remediation": {}, "score_after": None},
    ],
)
def test_deterministic_report_passes_the_honesty_gate(over: dict[str, Any]) -> None:
    state = scan_state(**over)
    report = deterministic_report(state, note="AI unavailable")
    assert_report_honest(report)
    assert report.disclaimer == DISCLAIMER
    assert [n.url for n in report.pages_not_audited] == ["https://example.gov/1"]
    assert report.manual_checklist and report.score_method
    if over.get("ai_unavailable"):
        assert report.ai_banner == AI_BANNER
    if over.get("partial_reason") or over.get("remediation_stopped"):
        assert report.partial_reason
        assert any("partial" in c.text for c in report.summary)


def test_deterministic_report_content() -> None:
    state = scan_state()
    report = deterministic_report(state)
    label, button = label_id(state), button_id(state)
    statuses = {i.cluster_id: i.status for i in report.issues}
    assert statuses[label] == "fixed_verified" and statuses[button] == "needs_human"
    assert "open" in statuses.values()  # the third cluster was not selected
    [fix] = report.verified_fixes
    assert fix.fix_id == f"{label}-a2" and fix.checks == ["page 0 axe:label: 1 → 0"]
    assert fix.wording_review == ["E-mail address"]
    assert [n.cluster_id for n in report.needs_human] == [button]
    ids = {i.id for i in report.manual_checklist}
    assert {"alt_accuracy", "wording", "captions"} <= ids
    texts = [c.text for c in report.summary]
    assert texts[0] == "Automated checks grouped their findings into 3 issues on 1 audited page."
    assert "54 as found and 81 with the verified fixes applied" in texts[3]
    after = {i.cluster_id: i.after for i in report.issues}
    assert after[label] == ClusterAfter(before=2, after=0)


def test_user_supplied_urls_and_selectors_pass_the_gate() -> None:
    url = "https://example.com/ada-compliant-guide"
    state = scan_state(start_url=url)
    state.pages[0].url = url
    state.pages[1].url = "https://example.com/fully-accessible-services"
    state.clusters[0] = state.clusters[0].model_copy(
        update={"pages": [url], "selectors": ["#ada-compliant-form"]}
    )
    report = deterministic_report(state)
    assert url in report.pages_audited
    assert_report_honest(report)  # identifiers are not claims
    claim = f"Automated checks on {url} grouped their findings into 3 issues."
    data = draft_data(state, [claim, "The form #ada-compliant-form needs a label."])
    ReportDraft.model_validate(data, context=context(state))  # prose around URLs is fine
    with pytest.raises(ValidationError, match="banned wording"):
        ReportDraft.model_validate(
            draft_data(state, [f"{url} is now compliant."]), context=context(state)
        )
    leaky = report.model_copy(update={"origin_note": f"{url} is fully accessible"})
    with pytest.raises(HonestyError, match="fully accessible"):
        assert_report_honest(leaky)


def test_third_party_text_is_neutralized() -> None:
    state = scan_state()
    cluster = state.clusters[0].model_copy(update={"title": "Make the form ADA-compliant"})
    state.clusters[0] = cluster
    report = deterministic_report(state)
    assert_report_honest(report)
    assert any("[wording removed]" in i.title for i in report.issues)


def test_gate_catches_code_written_text() -> None:
    report = deterministic_report(scan_state(), note="the site is now non-compliant")
    with pytest.raises(HonestyError, match="non-compliant"):
        assert_report_honest(report)


# ---- the Reporter's draft ------------------------------------------------------------------


def context(state: ScanState) -> dict[str, Any]:
    f = facts(state)
    return {"refs": f.refs, "cluster_ids": {c.id for c in f.clusters}, "numbers": f.numbers}


def draft_data(state: ScanState, summary: list[str], refs: list[str] | None = None) -> Any:
    label = label_id(state)
    return {
        "executive_summary": [{"text": s, "refs": refs or ["scan"]} for s in summary],
        "issue_explanations": [
            {"cluster_id": f"[{label}]", "plain_language": "Screen reader users hear an "
             "unlabeled field.", "refs": ["[axe:p0:label]"]}
        ],
        "next_steps": [{"text": "Fix the send button by hand.", "refs": [f"{label}-a2"]}],
    }  # fmt: skip


def test_realistic_draft_is_valid() -> None:
    state = scan_state()
    label = label_id(state)
    summary = [
        "Automated checks grouped their findings into 3 issues on 1 audited page.",
        f"1 of the 2 issues selected for fixing has a fix verified in a browser [{label}-a2].",
        "Checked against WCAG 2.1 Level AA; the label problem fails SC 4.1.2.",
        "The automated-check score is 54 as found and 81 with the verified fixes, up 27.",
        "On the re-audited page, the affected elements went from 2 to 0.",
    ]
    draft = ReportDraft.model_validate(draft_data(state, summary), context=context(state))
    assert draft.issue_explanations[0].cluster_id == label  # brackets stripped
    assert draft.issue_explanations[0].refs == ["axe:p0:label"]


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("The site is now compliant.", "banned wording"),
        ("Every page is fully accessible.", "banned wording"),
        ("The score is now 95.", "numbers not in the scan data ['95']"),
        ("About 80% of problems were fixed.", "numbers not in the scan data ['80']"),
        ("12 issues were found.", "numbers not in the scan data ['12']"),
    ],
)
def test_invalid_drafts(text: str, error: str) -> None:
    state = scan_state()
    with pytest.raises(ValidationError, match=error.replace("[", r"\[").replace("]", r"\]")):
        ReportDraft.model_validate(draft_data(state, [text]), context=context(state))


def test_unknown_refs_and_clusters() -> None:
    state = scan_state()
    data = draft_data(state, ["Problems were found."], refs=["axe:p9:made-up"])
    with pytest.raises(ValidationError, match="unknown ids"):
        ReportDraft.model_validate(data, context=context(state))
    data = draft_data(state, ["Problems were found."])
    data["issue_explanations"][0]["cluster_id"] = "c99"
    with pytest.raises(ValidationError, match="unknown clusters"):
        ReportDraft.model_validate(data, context=context(state))


# ---- critic, revision and assembly ---------------------------------------------------------


def test_assemble_and_drop_rules() -> None:
    state = scan_state()
    base = deterministic_report(state)
    first = ReportDraft.model_validate(draft_data(state, ["Problems were found.", "All fixed."]))
    flagged = {"summary[1]"}
    # no revision: flagged claims fall back to deterministic text
    assert flagged_unchanged(first, None, flagged) == {"summary[1]"}
    # a revision that rewrote the claim keeps it; one that left it word for word drops it
    rewritten = ReportDraft.model_validate(draft_data(state, ["Problems were found.", "Some."]))
    assert flagged_unchanged(first, rewritten, flagged) == set()
    assert flagged_unchanged(first, first, flagged) == {"summary[1]"}

    critic = CriticResult(ran=True, passes=1, violations=[
        CriticViolation(claim="summary[1]", rule="overclaim", explanation="x")
    ])  # fmt: skip
    report = assemble(base, first, critic, {"summary[1]"})
    assert report.origin == "ai" and [c.text for c in report.summary] == ["Problems were found."]
    assert report.critic.dropped == ["summary[1]"]
    label = label_id(state)
    explained = {i.cluster_id: i.explanation for i in report.issues}
    assert explained[label].startswith("Screen reader users")
    assert_report_honest(report)
    assert any("Fix the send button" in t for t in report_texts(report))


def test_claim_lines_and_critic_ids() -> None:
    state = scan_state()
    base = deterministic_report(state)
    text, ids = claim_lines(base)
    assert "summary[0]" in ids and f"issue:{label_id(state)}" in ids
    assert "summary[0]: Automated checks grouped" in text
    CriticReview.model_validate(
        {"violations": [{"claim": "summary[0]", "rule": "overclaim", "explanation": "x"}]},
        context={"claim_ids": ids},
    )
    with pytest.raises(ValidationError, match="unknown claim ids"):
        CriticReview.model_validate(
            {"violations": [{"claim": "summary[9]", "rule": "other", "explanation": "x"}]},
            context={"claim_ids": ids},
        )


def test_critic_violation_cleanup() -> None:
    v = CriticViolation.model_validate(
        {
            "claim": "summary[1]: Fix [c1-a1] was applied and the score reached 100.",
            "rule": "overclaim",
            "explanation": "A score of 100 implies the page is fully accessible.",
        }
    )
    assert v.claim == "summary[1]"
    assert v.explanation == "A score of 100 implies the page is [wording removed]."
    assert CriticViolation(claim="[issue:c3]", rule="other", explanation="x").claim == "issue:c3"


def test_prompt_inputs() -> None:
    state = scan_state()
    f = facts(state)
    rendered = render_facts(state, f)
    assert "fix verified in a browser: 1" in rendered
    assert "score as found: 54. With the verified fixes applied: 81." in rendered
    assert "NOT audited: https://example.gov/1" in rendered
    issues = render_issues(deterministic_report(state))
    assert "status fixed_verified" in issues and "re-audit: 2 → 0" in issues
