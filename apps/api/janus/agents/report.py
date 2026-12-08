"""The report: built by code from scan data; AI prose only where it passes the honesty rules.

`deterministic_report` always works (no LLM). `assemble` swaps in the Compliance Reporter's
claims after they passed validation (ids, numbers, banned phrases) and the Honesty Critic.
`assert_report_honest` is the final gate over every string in the report, including the
code-written ones.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from janus.agents.checklist import manual_checklist
from janus.agents.scoring import SCORE_METHOD
from janus.core.honesty import (
    DEFAULT_BANNED,
    IDENTIFIER_FIELDS,
    allowed_numbers,
    assert_honest,
    neutralize,
    strings_in,
)
from janus.models.agents import IssueCluster
from janus.models.evidence import EvidenceItem
from janus.models.remediation import RemediationItem
from janus.models.report import (
    SCAN_REF,
    Claim,
    CriticResult,
    IssueStatus,
    NeedsHuman,
    NotAudited,
    Report,
    ReportDraft,
    ReportFinding,
    ReportFix,
    ReportIssue,
)
from janus.models.scan import ScanState

AI_BANNER = "AI analysis unavailable - showing automated checks."
DISCLAIMER = (
    "Automated checks find only part of accessibility problems. These results are not a "
    "conformance claim and Janus doesn't certify conformance; manual review (screen readers, "
    "captions, cognitive load, meaningful sequence, and more) is still required."
)
_STATUS: dict[str, IssueStatus] = {
    "verified": "fixed_verified",
    "partly_fixed": "partly_fixed",
    "needs_human": "needs_human",
    "not_attempted": "not_attempted",
    "pending": "not_attempted",
    "rejected": "needs_human",
}


@dataclass
class Facts:
    """Everything a report may say, computed from the scan."""

    pages_audited: list[str]
    clusters: list[IssueCluster]
    selected: list[str]
    remediation: dict[str, RemediationItem]
    verified: list[str]
    needs_human: list[str]
    not_attempted: list[str]
    score_before: int | None
    score_after: int | None
    refs: set[str] = field(default_factory=set[str])
    numbers: set[str] = field(default_factory=set[str])
    partly_fixed: list[str] = field(default_factory=list[str])


def _evidence(state: ScanState) -> dict[str, EvidenceItem]:
    return {e.id: e for p in state.pages for e in p.evidence}


def facts(state: ScanState) -> Facts:
    rem = state.remediation
    f = Facts(
        pages_audited=[p.url for p in state.pages if p.status == "audited"],
        clusters=list(state.clusters),
        selected=[t.cluster_id for t in state.triaged if t.selected],
        remediation=rem,
        verified=[c for c, i in rem.items() if i.status == "verified"],
        needs_human=[c for c, i in rem.items() if _STATUS[i.status] == "needs_human"],
        not_attempted=[c for c, i in rem.items() if _STATUS[i.status] == "not_attempted"],
        score_before=state.score_before,
        score_after=state.score_after,
        partly_fixed=[c for c, i in rem.items() if i.status == "partly_fixed"],
    )
    fix_ids = [a.proposal.id for i in rem.values() for a in i.attempts]
    f.refs = {SCAN_REF} | set(_evidence(state)) | {c.id for c in state.clusters} | set(fix_ids)
    values: list[object] = [
        100,  # the score scale ("54 out of 100")
        len(f.pages_audited),
        len(state.pages),
        len(f.clusters),
        len(f.selected),
        len(f.verified),
        len(f.needs_human),
        len(f.not_attempted),
        len(f.partly_fixed),
        state.score_before,
        state.score_after,
        len(rem),
    ]
    if state.score_before is not None and state.score_after is not None:
        values.append(abs(state.score_after - state.score_before))
    texts: list[str] = []
    for c in state.clusters:
        values += [c.page_count, len(c.selectors), len(c.evidence_ids)]
        texts += [c.title, c.root_cause, *c.wcag_sc]
    for e in _evidence(state).values():
        values.append(e.instances)
        texts.append(e.detail)
    for item in rem.values():
        values.append(len(item.attempts))
        for a in item.attempts:
            if a.verification:
                values += [a.verification.violations_before, a.verification.violations_after]
                values += [c.before for c in a.verification.checks]
                values += [c.after for c in a.verification.checks]
    if state.final_audit:
        for after in state.final_audit.clusters.values():
            values += [after.before, after.after]
    f.numbers = allowed_numbers(values, texts)
    return f


def _fix_id(item: RemediationItem) -> str | None:
    return item.last.proposal.id if item.last is not None else None


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def summary_claims(state: ScanState, f: Facts) -> list[Claim]:
    """The deterministic executive summary (also the fallback for dropped AI claims)."""
    claims = [
        Claim(
            text="Automated checks grouped their findings into "
            f"{_plural(len(f.clusters), 'issue')} on "
            f"{_plural(len(f.pages_audited), 'audited page')}.",
            refs=[c.id for c in f.clusters[:5]] or [SCAN_REF],
        )
    ]
    if f.remediation:
        fixed = [_fix_id(f.remediation[c]) or c for c in f.verified]
        claims.append(
            Claim(
                text=f"{len(f.verified)} of the {_plural(len(f.remediation), 'issue')} selected "
                "for fixing have a fix that was applied and re-tested in a browser.",
                refs=fixed or list(f.remediation)[:5],
            )
        )
    if f.partly_fixed:
        n = len(f.partly_fixed)
        claims.append(
            Claim(
                text=f"{_plural(n, 'issue')} {'is' if n == 1 else 'are'} partly fixed: the fix "
                "was re-tested for some findings, and the rest need a person.",
                refs=[_fix_id(f.remediation[c]) or c for c in f.partly_fixed][:5],
            )
        )
    if f.needs_human:
        claims.append(
            Claim(
                text=f"{_plural(len(f.needs_human), 'issue')} "
                f"{'needs' if len(f.needs_human) == 1 else 'need'} a person to fix or confirm.",
                refs=f.needs_human[:5],
            )
        )
    if f.score_before is not None:
        if f.score_after is not None:
            text = (
                f"The automated-check score is {f.score_before} as found and {f.score_after} "
                "with the verified fixes applied."
            )
        else:
            text = f"The automated-check score is {f.score_before}; no after-score was measured."
        claims.append(Claim(text=text, refs=[SCAN_REF]))
    if state.partial_reason or state.remediation_stopped:
        why = state.partial_reason or state.remediation_stopped
        claims.append(Claim(text=f"These results are partial: {why}.", refs=[SCAN_REF]))
    return claims


def open_parts(item: RemediationItem) -> list[str]:
    """The findings of a partly fixed issue that still need a person ("kind: why")."""
    return list(
        dict.fromkeys(
            f"{f.kind}: {f.reason}" if f.reason else f.kind
            for f in item.findings
            if f.status != "verified"
        )
    )


def _findings(item: RemediationItem) -> list[ReportFinding]:
    seen: dict[tuple[str, str], ReportFinding] = {}
    for f in item.findings:
        seen.setdefault(
            (f.kind, f.status),
            ReportFinding(kind=f.kind, status=f.status, reason=neutralize(f.reason)),
        )
    return list(seen.values())


def _explanation(cluster: IssueCluster, evidence: dict[str, EvidenceItem]) -> str:
    detail = next((evidence[e].detail for e in cluster.evidence_ids if e in evidence), "")
    text = cluster.root_cause or detail or cluster.title
    return neutralize(text)


def build_issues(state: ScanState) -> list[ReportIssue]:
    evidence = _evidence(state)
    by_id = {c.id: c for c in state.clusters}
    after = state.final_audit.clusters if state.final_audit else {}
    issues: list[ReportIssue] = []
    for t in state.triaged:
        c = by_id[t.cluster_id]
        item = state.remediation.get(c.id)
        status: IssueStatus = _STATUS[item.status] if item else "open"
        reason = item.reason if item else "not selected for fixing in this scan (lower priority)"
        issues.append(
            ReportIssue(
                cluster_id=c.id,
                title=neutralize(c.title),
                wcag_sc=list(c.wcag_sc),
                impact=c.impact,
                confidence=c.confidence,
                pages=list(c.pages),
                status=status,
                reason=neutralize(reason) if reason else None,
                fix_id=_fix_id(item) if item else None,
                explanation=_explanation(c, evidence),
                refs=list(c.evidence_ids[:8]),
                after=after.get(c.id),
                findings=_findings(item) if item else [],
            )
        )
    return issues


def build_fixes(state: ScanState) -> list[ReportFix]:
    out: list[ReportFix] = []
    for item in state.remediation.values():
        last = item.last
        if item.status not in ("verified", "partly_fixed"):
            continue
        if last is None or last.verification is None:
            continue
        v = last.verification
        out.append(
            ReportFix(
                fix_id=last.proposal.id,
                cluster_id=item.cluster_id,
                patch_type=last.proposal.patch_type,
                attempts=len(item.attempts),
                checks=[f"page {c.page_index} {c.check}: {c.before} → {c.after}" for c in v.checks],
                wording_review=list(last.proposal.wording_review),
                evidence=list(v.evidence),
                still_open=[neutralize(o) for o in open_parts(item)]
                if item.status == "partly_fixed"
                else [],
            )
        )
    return out


def deterministic_report(state: ScanState, *, note: str | None = None) -> Report:
    f = facts(state)
    by_id = {c.id: c for c in state.clusters}
    signals = {e.kind for p in state.pages for e in p.evidence}
    if any(a.proposal.wording_review for i in state.remediation.values() for a in i.attempts):
        signals.add("wording_review")
    if any(p.consent_banner for p in state.pages):
        signals.add("consent_banner")
    score_note = None
    if f.score_after is None and f.score_before is not None:
        audit = state.final_audit
        score_note = (
            f"No after-score: {audit.skipped_reason}."
            if audit and audit.skipped_reason
            else "No after-score: the re-audit could not run on every page."
            if audit and audit.errors
            else None
        )
    return Report(
        origin="deterministic",
        origin_note=note,
        ai_banner=AI_BANNER if state.ai_unavailable else None,
        score_before=f.score_before,
        score_after=f.score_after,
        score_note=score_note,
        score_method=SCORE_METHOD,
        pages_audited=f.pages_audited,
        pages_not_audited=[
            NotAudited(url=p.url, reason=p.not_audited_reason or "not audited")
            for p in state.pages
            if p.status == "not_audited"
        ],
        partial_reason=state.partial_reason or state.remediation_stopped,
        summary=summary_claims(state, f),
        issues=build_issues(state),
        verified_fixes=build_fixes(state),
        needs_human=[
            NeedsHuman(
                cluster_id=c,
                title=neutralize(by_id[c].title),
                reason=neutralize(state.remediation[c].reason or "needs review"),
            )
            for c in f.needs_human
            if c in by_id
        ]
        + [
            NeedsHuman(
                cluster_id=c,
                title=neutralize(by_id[c].title),
                reason=neutralize(
                    "partly fixed; still open: " + "; ".join(open_parts(state.remediation[c]))
                ),
            )
            for c in f.partly_fixed
            if c in by_id
        ],
        manual_checklist=manual_checklist(
            images_found=any(p.images_found for p in state.pages), signals=signals
        ),
        disclaimer=DISCLAIMER,
    )


def flagged_unchanged(
    first: ReportDraft, revised: ReportDraft | None, flagged: set[str]
) -> set[str]:
    """Claims the critic flagged that must be dropped: all of them when there was no revision,
    otherwise those the revision left word for word."""
    if revised is None:
        return set(flagged)
    before = {cid: text for cid, text, _ in first.texts()}
    after = {cid: text for cid, text, _ in revised.texts()}
    return {cid for cid in flagged if cid in after and after[cid] == before.get(cid)}


def assemble(base: Report, draft: ReportDraft, critic: CriticResult, drop: set[str]) -> Report:
    """Replace the deterministic prose with the Reporter's; dropped claims fall back to the
    deterministic text."""
    summary = [c for n, c in enumerate(draft.executive_summary) if f"summary[{n}]" not in drop]
    explanations = {
        e.cluster_id: e for e in draft.issue_explanations if f"issue:{e.cluster_id}" not in drop
    }
    issues = [
        i.model_copy(
            update={"explanation": explanations[i.cluster_id].plain_language,
                    "refs": explanations[i.cluster_id].refs}
        )
        if i.cluster_id in explanations
        else i
        for i in base.issues
    ]  # fmt: skip
    next_steps = [c for n, c in enumerate(draft.next_steps) if f"next[{n}]" not in drop]
    return base.model_copy(
        update={
            "origin": "ai",
            "origin_note": None,
            "summary": summary or base.summary,
            "issues": issues,
            "next_steps": next_steps,
            "critic": critic.model_copy(update={"dropped": sorted(drop)}),
        }
    )


def report_texts(report: Report) -> list[str]:
    """Every prose string in the report (identifier fields such as URLs are left out)."""
    return strings_in(report.model_dump(), IDENTIFIER_FIELDS)


def assert_report_honest(report: Report, banned: list[str] | None = None) -> None:
    assert_honest(report_texts(report), banned or list(DEFAULT_BANNED))


# ---- prompt inputs ------------------------------------------------------------------------


def render_facts(state: ScanState, f: Facts) -> str:
    lines = [
        f"Pages audited ({len(f.pages_audited)}): " + ", ".join(f.pages_audited),
        f"Issues found: {len(f.clusters)}; selected for fixing: {len(f.remediation)}; "
        f"fix verified in a browser: {len(f.verified)}; need a person: {len(f.needs_human)}; "
        f"not attempted: {len(f.not_attempted)}"
        + (f"; partly fixed: {len(f.partly_fixed)}" if f.partly_fixed else ""),
        f"Automated-check score as found: {f.score_before}. With the verified fixes applied: "
        + (f"{f.score_after}." if f.score_after is not None else "not measured."),
    ]
    not_audited = [p for p in state.pages if p.status == "not_audited"]
    if not_audited:
        lines.append(
            "NOT audited: " + "; ".join(f"{p.url} ({p.not_audited_reason})" for p in not_audited)
        )
    if state.partial_reason or state.remediation_stopped:
        lines.append(f"Partial: {state.partial_reason or state.remediation_stopped}")
    return "\n".join(lines)


def render_issues(report: Report) -> str:
    lines: list[str] = []
    for i in report.issues:
        lines.append(
            f"[{i.cluster_id}] {i.title} | WCAG {', '.join(i.wcag_sc) or 'best practice'} | "
            f"impact {i.impact} | {len(i.pages)} page(s) | status {i.status}"
            + (f" | fix [{i.fix_id}]" if i.fix_id else "")
            + f" | evidence {', '.join(f'[{r}]' for r in i.refs[:6])}"
        )
        if i.reason:
            lines.append(f"    why: {i.reason[:300]}")
        if i.after:
            lines.append(f"    re-audit: {i.after.before} → {i.after.after} affected elements")
        if i.status == "partly_fixed":
            lines += [f"    finding {x.kind}: {x.status}" for x in i.findings]
    for fx in report.verified_fixes:
        lines.append(f"fix [{fx.fix_id}] for [{fx.cluster_id}]: {'; '.join(fx.checks)}")
    return "\n".join(lines) or "(no issues)"


def claim_lines(report: Report) -> tuple[str, set[str]]:
    """The report's claims with ids, for the Honesty Critic."""
    rows = [(f"summary[{n}]", c.text, c.refs) for n, c in enumerate(report.summary)]
    rows += [(f"issue:{i.cluster_id}", i.explanation, i.refs) for i in report.issues]
    rows += [(f"next[{n}]", c.text, c.refs) for n, c in enumerate(report.next_steps)]
    text = "\n".join(f"{cid}: {t} (refs: {', '.join(r)})" for cid, t, r in rows)
    return text, {cid for cid, _, _ in rows}
