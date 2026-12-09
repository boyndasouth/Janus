"""Plain-text rendering of a scan for the CLI."""

from __future__ import annotations

import difflib

from janus.agents.report import DISCLAIMER
from janus.flows.run import scan_status
from janus.llm.ledger import Usage
from janus.models.remediation import Attempt, RemediationItem
from janus.models.report import Report
from janus.models.scan import ScanState

__all__ = ["DISCLAIMER", "render_scan"]


def _usage_line(name: str, u: Usage) -> str:
    extra: list[str] = []
    if u.replayed:
        extra.append(f"{u.replayed} replayed")
    if u.failures:
        extra.append(f"{u.failures} failed")
    suffix = f" ({', '.join(extra)})" if extra else ""
    return (
        f"  {name:<26} {u.requests:>3} req  {u.total_tokens:>8,} tok "
        f"({u.prompt_tokens:,} in / {u.completion_tokens:,} out){suffix}"
    )


def render_scan(state: ScanState, *, max_attempts: int = 3) -> str:
    lines = [f"Janus scan of {state.start_url}  [{scan_status(state)}]", ""]

    planner = {
        "crawl_planner": "Crawl Planner",
        "previous_scan": "the scan this one repeats",
    }.get(state.plan_origin or "", "deterministic plan")
    audited = [p for p in state.pages if p.status == "audited"]
    not_audited = [p for p in state.pages if p.status == "not_audited"]
    lines.append(f"Pages audited ({len(audited)}, chosen by {planner}):")
    for p in audited:
        errors = f"  tool errors: {', '.join(sorted(p.tool_errors))}" if p.tool_errors else ""
        guess = f" ({p.template_guess})" if p.template_guess else ""
        lines.append(f"  {p.page_index}. {p.url}{guess} - {len(p.evidence)} finding(s){errors}")
    if not state.pages:
        lines.append("  (none: the start page could not be audited, e.g. disallowed by robots.txt)")
    elif not audited:
        lines.append("  (none)")
    if not_audited:
        lines += ["", f"NOT audited ({len(not_audited)}) - nothing was checked on these pages:"]
        for p in not_audited:
            lines.append(f"  {p.page_index}. {p.url} - {p.not_audited_reason}")

    notices: list[str] = []
    if state.ai_unavailable:
        notices.append(
            "AI analysis unavailable - showing automated checks."
            + (f" ({state.ai_unavailable_reason})" if state.ai_unavailable_reason else "")
        )
    for provider, why in sorted((state.providers_exhausted | state.quota_exhausted).items()):
        notices.append(f"Daily quota exhausted: {provider} {why}")
    if state.quota_exhausted:
        notices.append("LLM use stopped: every model in a chain is out of daily quota.")
    elif state.providers_exhausted:
        notices.append("Continued on the remaining models; exhausted providers were not called.")
    if state.partial_reason:
        notices.append(f"Partial results: {state.partial_reason}.")
    for failure in state.agent_failures:
        notices.append(f"Agent output rejected after retry: {failure}")
    if notices:
        lines += ["", "Notices:"] + [f"  ! {n}" for n in notices]

    by_id = {c.id: c for c in state.clusters}
    lines += ["", "Issue clusters (ranked by triage; * = selected for remediation):"]
    if not state.triaged:
        lines.append(
            "  (no issues found by automated checks on the audited pages)"
            if audited
            else "  (no page could be audited, so no results)"
        )
    for t in state.triaged:
        c = by_id[t.cluster_id]
        mark = "*" if t.selected else " "
        sc = ", ".join(c.wcag_sc) or "best practice (no WCAG SC)"
        merged = f" + merged {', '.join(t.merged_cluster_ids)}" if t.merged_cluster_ids else ""
        lines.append(f" {mark}{t.priority:>3}. [{c.id}] {c.title}{merged}")
        lines.append(
            f"        impact {c.impact} | {c.confidence} | WCAG {sc} | {t.reach} page(s) | "
            f"sources {', '.join(c.source_agents)} | effort {t.fix_effort} | score {t.score:g}"
        )
        if c.root_cause:
            lines.append(f"        root cause: {c.root_cause}")
        if t.origin == "triage_lead":
            lines.append(f"        why: {t.rationale}")
        if c.selectors:
            more = f" (+{len(c.selectors) - 5} more)" if len(c.selectors) > 5 else ""
            lines.append(f"        targets: {', '.join(c.selectors[:5])}{more}")

    dismissed = sum(len(p.dismissed) for p in state.pages)
    if dismissed:
        lines += ["", f"{dismissed} candidate finding(s) judged fine in context by a specialist."]

    lines += render_remediation(state, max_attempts)
    lines += render_score(state)
    if state.report is not None:
        lines += render_report(state.report)

    if state.usage is not None:
        u = state.usage
        lines += ["", f"LLM usage ({u.elapsed_s:g}s elapsed, est. cost ${u.total.cost_usd:.4f}):"]
        lines.append(_usage_line("total", u.total))
        if u.by_provider:
            lines.append(" by provider:")
            lines += [_usage_line(k, v) for k, v in u.by_provider.items()]
        if u.by_model:
            lines.append(" by model served:")
            lines += [_usage_line(k, v) for k, v in u.by_model.items()]
        if u.by_agent:
            lines.append(" by agent:")
            lines += [_usage_line(k, v) for k, v in u.by_agent.items()]

    lines += ["", state.report.disclaimer if state.report else DISCLAIMER]
    return "\n".join(lines)


_LABEL = {
    "verified": "VERIFIED",
    "partly_fixed": "PARTLY FIXED",
    "needs_human": "NEEDS HUMAN",
    "not_attempted": "NOT ATTEMPTED",
    "rejected": "REJECTED",
    "pending": "PENDING",
}


def _diff(before: str, after: str, where: str) -> list[str]:
    out = [f"      --- before ({where})", "      +++ after"]
    for line in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0):
        if line.startswith(("---", "+++", "@@")):
            continue
        out.append(f"      {line}")
    return out


def _attempt_lines(attempt: Attempt) -> list[str]:
    p, v = attempt.proposal, attempt.verification
    lines: list[str] = []
    applied = {(a.page_index, a.selector): a for a in (v.applied if v else [])}
    for e in p.edits:
        a = applied.get((e.page_index, e.selector))
        before = a.before_html if a else e.before_html
        after = a.after_html if a else (e.after_html or f"set {e.set} remove {e.remove}")
        lines += _diff(before, after, f"page {e.page_index}, {e.selector}")
    if p.css:
        lines += ["      +++ css (injected)"] + [f"      +{line}" for line in p.css.splitlines()]
    return lines


def _item_lines(item: RemediationItem, titles: dict[str, str], max_attempts: int) -> list[str]:
    title = titles.get(item.cluster_id, item.cluster_id)
    head = f"  {_LABEL[item.status]} [{item.cluster_id}] {title}"
    last = item.last
    if last is None:
        tail = " (decided without an AI call)" if item.routed_without_ai else ""
        return [head, f"      {item.reason or ''}{tail}"]
    p, v = last.proposal, last.verification
    checks = ", ".join(
        f"page {c.page_index} {c.check} {c.before} → {c.after}"
        + ("" if c.determinate else " (undetermined)")
        for c in (v.checks if v else [])
    )
    lines = [
        head,
        f"      attempt {len(item.attempts)}/{max_attempts} · {p.patch_type}"
        + (f" · {checks}" if checks else "")
        + f" · new violations: {len(v.new_violations) if v else '-'}",
    ]
    lines += _attempt_lines(last)
    if v and v.evidence:
        lines.append(f"      evidence: {', '.join(v.evidence)}")
    for n, earlier in enumerate(item.attempts[:-1], start=1):
        why = earlier.verification.reason if earlier.verification else "not verified"
        lines.append(f"      attempt {n} rejected: {why[:200]}")
    if p.wording_review:
        lines.append(f"      wording to confirm: {', '.join(repr(w) for w in p.wording_review)}")
    if v and v.status != "verified" and v.reason != item.reason:
        lines.append(f"      verifier: {v.status}: {v.reason[:300]}")
    if item.status != "verified" and item.reason:
        lines.append(f"      why: {item.reason[:300]}")
    if item.status == "partly_fixed":
        lines += [
            f"      finding {f.kind}: {f.status.replace('_', ' ')}"
            + (f" ({f.reason[:120]})" if f.reason and f.status != "verified" else "")
            for f in item.findings
        ]
    if item.combined_ok is True:
        lines.append("      re-audit with all verified fixes applied: still passes")
    return lines


def render_remediation(state: ScanState, max_attempts: int) -> list[str]:
    if not state.fix_enabled:
        return ["", "Remediation: turned off for this scan (--no-fix)."]
    items = list(state.remediation.values())
    if not items:
        return []
    count = {s: sum(i.status == s for i in items) for s in _LABEL}
    lines = [
        "",
        f"Remediation ({len(items)} selected: {count['verified']} verified, "
        + (f"{count['partly_fixed']} partly fixed, " if count["partly_fixed"] else "")
        + f"{count['needs_human']} need a human, {count['not_attempted']} not attempted; "
        f"{state.fix_rounds} fix round(s)):",
    ]
    if state.remediation_stopped:
        lines.append(f"  ! stopped early: {state.remediation_stopped}")
    titles = {c.id: c.title for c in state.clusters}
    order = {s: n for n, s in enumerate(_LABEL)}
    for item in sorted(items, key=lambda i: order[i.status]):
        lines += _item_lines(item, titles, max_attempts)
    return lines


def render_score(state: ScanState) -> list[str]:
    if state.score_before is None:
        return []
    audit = state.final_audit
    if state.score_after is not None and audit is not None:
        detail = f"re-audit of {len(audit.pages)} page(s) with all verified fixes applied"
        if audit.downgraded:
            detail += f"; downgraded: {', '.join(sorted(audit.downgraded))}"
        score = f"{state.score_before} → {state.score_after}  ({detail})"
    else:
        why = (audit.skipped_reason if audit else None) or "not measured"
        score = f"{state.score_before} → unchanged  ({why})"
    return ["", f"Score (automated checks only): {score}"]


def _critic_verdict(report: Report) -> str:
    c = report.critic
    if not c.ran:
        return c.note or "not run"
    if not c.violations:
        return "passed"
    verdict = f"{len(c.violations)} claim(s) flagged"
    if c.revised:
        verdict += ", revised once"
    if c.dropped:
        verdict += f", dropped {', '.join(c.dropped)}"
    return verdict


def render_report(report: Report) -> list[str]:
    if report.origin == "ai":
        source = f"AI-written; Honesty Critic: {_critic_verdict(report)}"
    else:
        source = f"from templates: {report.origin_note}" if report.origin_note else "from templates"
    lines = ["", f"Report ({source}):"]
    if report.ai_banner:
        lines.append(f"  ! {report.ai_banner}")
    lines += [f"  • {c.text} [{', '.join(c.refs)}]" for c in report.summary]
    if report.needs_human:
        lines.append("  Needs a human:")
        lines += [f"    - [{n.cluster_id}] {n.title}: {n.reason[:200]}" for n in report.needs_human]
    if report.next_steps:
        lines.append("  Next steps:")
        lines += [f"    - {c.text} [{', '.join(c.refs)}]" for c in report.next_steps]
    if report.pages_not_audited:
        lines.append("  NOT audited:")
        lines += [f"    - {n.url}: {n.reason}" for n in report.pages_not_audited]
    lines.append("  What automated testing can't tell you:")
    for item in report.manual_checklist:
        because = f" (because: {', '.join(item.triggered_by)})" if item.triggered_by else ""
        lines.append(f"    - {item.title}{because}")
    return lines
