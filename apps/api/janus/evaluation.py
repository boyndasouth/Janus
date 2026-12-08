"""Eval metrics for one scan against fixtures/expected.yaml (SPEC §11).

- fix_verified_rate: verified fixes / issues with at least one attempted fix, reported two
  ways: over all attempts, and over attempts that can be verified at all (excluding issues
  that always need a human by design: alt text, whose accuracy code can't check, and
  specialist judgments with no automated re-check). The 0.70 target applies to the second.
- false_verify_rate: fixes verified one at a time that the stricter combined re-audit rejected,
  or whose targeted finding still appears in the re-audit, / fixes ever verified
- honesty_violations: banned phrases anywhere in the report and the CLI text
- expectations: each seeded issue's remediation outcome vs its `fix.expect`
- detection: seeded issues found (recall); precision = findings that match a seeded or
  listed `incidental` issue / all findings (a finding is one evidence item: a rule on one
  page with its instances); must_not_flag hits are always false positives
"""

from __future__ import annotations

from pathlib import Path
from statistics import median
from typing import Any, Literal, cast

import yaml
from pydantic import BaseModel

from janus.agents.fixability import AXE_ALT_RULES, RETRY_ON_DECLINE, check_for
from janus.agents.report import report_texts
from janus.core.honesty import find_banned
from janus.flows.remediate import worst
from janus.models.evidence import EvidenceItem
from janus.models.remediation import FindingStatus, RemediationItem
from janus.models.scan import ScanState

FIX_VERIFIED_TARGET = 0.70
"""SPEC §11 target, applied to the rate over verifiable attempts."""

_SOURCE = {"axe": "axe", "aria": "aria", "keyboard": "keyboard", "vision": "vision", "llm": "aria"}


class Seed(BaseModel):
    id: str
    detector: str
    rule: str
    selector: str | None = None
    name: str | None = None
    fix: dict[str, str] | None = None


class Negative(BaseModel):
    detector: str
    rule: str
    selector: str | None = None
    name: str | None = None


class Incidental(BaseModel):
    """A real problem the fixture has besides its seeded issues: a correct finding, so it counts
    for precision but not for recall or fix expectations. Listed only with a reason."""

    detector: str
    rule: str
    selector: str | None = None
    name: str | None = None
    reason: str


class PageExpectation(BaseModel):
    issues: list[Seed]
    must_not_flag: list[Negative] = []
    incidental: list[Incidental] = []


def load_expected(path: Path) -> dict[str, PageExpectation]:
    raw = cast(dict[str, Any], yaml.safe_load(path.read_text("utf-8")))
    return {
        name: PageExpectation.model_validate(spec)
        for name, spec in cast(dict[str, Any], raw["pages"]).items()
    }


def matches(seed: Seed | Negative | Incidental, item: EvidenceItem) -> bool:
    if item.source != _SOURCE[seed.detector] or item.kind != seed.rule:
        return False
    if seed.name is not None and f'(name: "{seed.name.lower()}")' not in item.detail.lower():
        return False  # aria findings carry their accessible name in the detail
    return seed.selector is None or seed.selector in item.selectors


Outcome = Literal["verified", "needs_human", "not_attempted", "open", "not_detected"]


class SeedResult(BaseModel):
    """`outcome` comes from the seed's own findings (RemediationItem.findings): `verified` only
    when every matched finding verified, otherwise the worst of them (a rejected finding
    counts as needs_human, where the issue ends after its last attempt). Matched findings that
    no issue lists fall back to their issue's status."""

    seed: str
    detected: bool
    outcome: Outcome
    expected: str | None
    ok: bool | None
    """None when the seed has no fix expectation."""
    same_as: str | None = None
    """The seed this one duplicates (`fix.same_as`): the same problem reported by another
    detector. It is graded ok when the Triage Lead merged the two into one issue and both
    ended the same way, as well as when it ends as `expected` on its own."""
    ok_strict: bool | None = None
    """`outcome == expected` only (no `same_as`), so the grading change can be reported
    apart from model behaviour."""
    outcome_issue_level: Outcome | None = None
    """The issue's own status (a partly fixed issue counts as needs_human), as graded before
    per-finding outcomes."""
    ok_issue_level: bool | None = None


class DeclineRetry(BaseModel):
    kinds: list[str]
    status: str
    """How the issue ended after the retry (verified only through the Verifier)."""


class ScanMetrics(BaseModel):
    page: str
    attempted: int
    verified: int
    attempted_verifiable: int
    """Attempts excluding issues that always need a human by design (alt text, judgments)."""
    verified_verifiable: int
    ever_verified: int
    false_verified: int
    honesty_violations: list[str]
    seeds: list[SeedResult]
    false_positives: int
    """Findings that hit a must_not_flag control."""
    findings: int = 0
    findings_correct: int = 0
    """Findings matching a seeded or incidental issue (and no must_not_flag control)."""
    labeled: bool = True
    """False for pages without fixtures/expected.yaml entries (the mini-site): no detection
    metrics, only fixes, honesty and cost."""
    decline_retries: list[DeclineRetry] = []
    """Issues the Fix Author declined on their first try that went once to the next model."""
    partly_fixed: int = 0
    """Issues whose fix verified for some findings while the rest need a person."""
    targeted_findings: int = 0
    """Targeted findings of attempted issues."""
    verified_findings: int = 0
    requests: int
    tokens: int
    seconds: float
    pages_audited: int = 1
    """Pages the scan audited (cost per page = tokens or seconds / pages_audited)."""
    requests_by_model: dict[str, int] = {}
    """Requests per served model (replayed ones count under the model that was recorded)."""


def _cluster_of(state: ScanState, item: EvidenceItem) -> str | None:
    return next((c.id for c in state.clusters if item.id in c.evidence_ids), None)


def _item_for(state: ScanState, cluster_id: str) -> RemediationItem | None:
    direct = state.remediation.get(cluster_id)
    if direct is not None:
        return direct
    for t in state.triaged:  # merged into another cluster by the Triage Lead
        if cluster_id in t.merged_cluster_ids:
            return state.remediation.get(t.cluster_id)
    return None


def human_by_design(state: ScanState, item: RemediationItem) -> bool:
    """True when the issue can never end `verified`: it sets alt text (axe alt rule or a
    Vision verdict) or comes from a specialist judgment with no automated re-check."""
    evidence = {e.id: e for p in state.pages for e in p.evidence}
    for eid in item.evidence_ids:
        e = evidence.get(eid)
        if e is None:
            continue
        if check_for(e) in ("vision", "judgment") or (
            e.source == "axe" and e.kind in AXE_ALT_RULES
        ):
            return True
    return False


def _false_verified(state: ScanState, item: RemediationItem) -> bool:
    """Verified alone, but the combined re-audit rejected it or its finding is still there."""
    if item.combined_ok is False:
        return True
    audit = state.final_audit
    if item.status != "verified" or audit is None or not audit.ran:
        return False
    evidence = {e.id: e for p in state.pages for e in p.evidence}
    for eid in item.evidence_ids:
        before = evidence.get(eid)
        if before is None or before.source == "vision" or before.page_index not in audit.evidence:
            continue
        for after in audit.evidence[before.page_index]:
            same = after.source == before.source and after.kind == before.kind
            if same and set(after.selectors) & {t.selector for t in item.targets}:
                return True
    return False


def _issue_outcome(item: RemediationItem | None) -> Outcome:
    if item is None:
        return "open"
    if item.status == "partly_fixed":
        return "needs_human"
    return cast(Outcome, item.status)


def _finding_outcome(
    hits: list[EvidenceItem], item: RemediationItem | None, listed: dict[str, FindingStatus]
) -> Outcome:
    statuses: list[FindingStatus] = [listed[h.id] for h in hits if h.id in listed]
    if not statuses:
        return _issue_outcome(item)
    if all(s == "verified" for s in statuses):
        return "verified"
    bad = worst(statuses)
    return "needs_human" if bad == "rejected" else bad


def _grade(
    seeds: list[Seed], graded: dict[str, tuple[Outcome, RemediationItem | None]]
) -> dict[str, tuple[bool | None, bool | None]]:
    """seed id -> (ok, ok_strict) for one way of finding outcomes."""
    out: dict[str, tuple[bool | None, bool | None]] = {}
    for seed in seeds:
        outcome, item = graded[seed.id]
        want = seed.fix.get("expect") if seed.fix else None
        same_as = seed.fix.get("same_as") if seed.fix else None
        strict = None if want is None else outcome == want
        ok = strict
        if want is not None and not strict and same_as in graded:
            other_outcome, other_item = graded[same_as]
            # merged into the very same issue as the seed it duplicates, with its outcome
            ok = item is not None and item is other_item and outcome == other_outcome
        out[seed.id] = (ok, strict)
    return out


def _correct(item: EvidenceItem, expected: PageExpectation) -> bool:
    if any(matches(neg, item) for neg in expected.must_not_flag):
        return False
    return any(matches(s, item) for s in [*expected.issues, *expected.incidental])


def scan_metrics(
    page: str, state: ScanState, expected: PageExpectation | None, text: str
) -> ScanMetrics:
    labeled = expected is not None
    expected = expected or PageExpectation(issues=[])
    evidence = [e for p in state.pages for e in p.evidence]
    seeds: list[SeedResult] = []
    listed: dict[str, FindingStatus] = {
        f.evidence_id: f.status for i in state.remediation.values() for f in i.findings
    }
    by_finding: dict[str, tuple[Outcome, RemediationItem | None]] = {}
    by_issue: dict[str, tuple[Outcome, RemediationItem | None]] = {}
    detected: dict[str, bool] = {}
    for seed in expected.issues:
        hits = [e for e in evidence if matches(seed, e)]
        detected[seed.id] = bool(hits)
        if not hits:
            by_finding[seed.id] = by_issue[seed.id] = ("not_detected", None)
            continue
        cluster = _cluster_of(state, hits[0])
        item = _item_for(state, cluster) if cluster else None
        by_finding[seed.id] = (_finding_outcome(hits, item, listed), item)
        by_issue[seed.id] = (_issue_outcome(item), item)
    finding_ok = _grade(expected.issues, by_finding)
    issue_ok = _grade(expected.issues, by_issue)
    for seed in expected.issues:
        ok, strict = finding_ok[seed.id]
        seeds.append(
            SeedResult(
                seed=seed.id,
                detected=detected[seed.id],
                outcome=by_finding[seed.id][0],
                expected=seed.fix.get("expect") if seed.fix else None,
                ok=ok,
                same_as=seed.fix.get("same_as") if seed.fix else None,
                ok_strict=strict,
                outcome_issue_level=by_issue[seed.id][0],
                ok_issue_level=issue_ok[seed.id][0],
            )
        )
    items = list(state.remediation.values())
    targeted = [
        f for i in items if i.attempts for f in i.findings if f.evidence_id in i.evidence_ids
    ]
    verifiable = [i for i in items if i.attempts and not human_by_design(state, i)]
    ever = [
        i for i in items if any(a.verification and a.verification.status == "verified"
                                for a in i.attempts)
    ]  # fmt: skip
    texts = [text] + (report_texts(state.report) if state.report else [])
    usage = state.usage
    return ScanMetrics(
        page=page,
        attempted=sum(bool(i.attempts) for i in items),
        verified=sum(i.status == "verified" for i in items),
        attempted_verifiable=len(verifiable),
        verified_verifiable=sum(i.status == "verified" for i in verifiable),
        ever_verified=len(ever),
        false_verified=sum(_false_verified(state, i) for i in ever),
        honesty_violations=sorted({h for t in texts for h in find_banned(t)}),
        seeds=seeds,
        partly_fixed=sum(i.status == "partly_fixed" for i in items),
        targeted_findings=len(targeted),
        verified_findings=sum(f.status == "verified" for f in targeted),
        false_positives=sum(
            1 for neg in expected.must_not_flag for e in evidence if matches(neg, e)
        ),
        findings=len(evidence) if labeled else 0,
        findings_correct=sum(_correct(e, expected) for e in evidence) if labeled else 0,
        labeled=labeled,
        decline_retries=[
            DeclineRetry(kinds=i.kinds, status=i.status) for i in items if i.decline_retry
        ],
        requests=usage.total.requests if usage else 0,
        tokens=usage.total.total_tokens if usage else 0,
        seconds=usage.elapsed_s if usage else 0.0,
        pages_audited=max(1, len(state.pages)),
        requests_by_model={m: u.requests for m, u in usage.by_model.items()} if usage else {},
    )


def summarize(results: list[ScanMetrics]) -> dict[str, Any]:
    attempted = sum(r.attempted for r in results)
    ever = sum(r.ever_verified for r in results)
    seeds = [s for r in results for s in r.seeds]
    labeled = [r for r in results if r.labeled]
    graded = [s for s in seeds if s.ok is not None]

    def rate(n: int, d: int) -> float | None:
        return round(n / d, 3) if d else None

    verifiable = rate(
        sum(r.verified_verifiable for r in results), sum(r.attempted_verifiable for r in results)
    )
    return {
        "fix_verified_rate": rate(sum(r.verified for r in results), attempted),
        "fix_verified_rate_verifiable": verifiable,
        "fix_verified_target": FIX_VERIFIED_TARGET,
        "meets_fix_verified_target": verifiable is not None and verifiable >= FIX_VERIFIED_TARGET,
        "false_verify_rate": rate(sum(r.false_verified for r in results), ever),
        "honesty_violations": sum(len(r.honesty_violations) for r in results),
        "expectation_match": rate(sum(bool(s.ok) for s in graded), len(graded)),
        "expectation_match_without_same_as": rate(
            sum(bool(s.ok_strict if s.same_as else s.ok) for s in graded), len(graded)
        ),
        "expectation_match_issue_level": rate(
            sum(bool(s.ok_issue_level) for s in graded), len(graded)
        ),
        "partly_fixed_issues": sum(r.partly_fixed for r in results),
        "finding_verified_rate": rate(
            sum(r.verified_findings for r in results), sum(r.targeted_findings for r in results)
        ),
        "detection_recall": rate(sum(s.detected for s in seeds), len(seeds)),
        "detection_precision": rate(
            sum(r.findings_correct for r in labeled), sum(r.findings for r in labeled)
        ),
        "must_not_flag_hits": sum(r.false_positives for r in results),
        "requests": sum(r.requests for r in results),
        "tokens": sum(r.tokens for r in results),
        "attempted": attempted,
        "verified": sum(r.verified for r in results),
        "median_page_seconds": round(median(r.seconds for r in results), 1) if results else None,
        **_five_page_estimate(results),
        "decline_retries": _decline_retries(results),
    }


SCAN_PAGES_FOR_COST = 5
"""SPEC §11 tracks cost and latency per 5-page scan."""


def _five_page_estimate(results: list[ScanMetrics]) -> dict[str, float | int | None]:
    """Rough cost of a 5-page scan: 5 × the median cost per audited page. An estimate, not a
    measurement: the eval scans 1–2 pages each, and part of a scan's cost (triage, report)
    does not grow with pages. Seconds of a replayed run measure the tools only."""
    if not results:
        return {"est_tokens_per_5_page_scan": None, "est_seconds_per_5_page_scan": None}
    tokens = median(r.tokens / r.pages_audited for r in results)
    seconds = median(r.seconds / r.pages_audited for r in results)
    return {
        "est_tokens_per_5_page_scan": round(tokens * SCAN_PAGES_FOR_COST),
        "est_seconds_per_5_page_scan": round(seconds * SCAN_PAGES_FOR_COST, 1),
    }


def _decline_retries(results: list[ScanMetrics]) -> dict[str, dict[str, int]]:
    """Per kind in fixability.RETRY_ON_DECLINE: issues retried on the next model, and how many
    of those ended verified (so a kind that never helps can be dropped from the list)."""
    out: dict[str, dict[str, int]] = {}
    for r in results:
        for d in r.decline_retries:
            for kind in d.kinds:
                if kind in RETRY_ON_DECLINE:
                    entry = out.setdefault(kind, {"retried": 0, "verified": 0})
                    entry["retried"] += 1
                    entry["verified"] += d.status == "verified"
    return out
