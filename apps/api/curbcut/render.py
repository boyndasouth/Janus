"""Plain-text rendering of a scan for the CLI."""

from __future__ import annotations

from curbcut.flows.run import scan_status
from curbcut.llm.ledger import Usage
from curbcut.models.scan import ScanState

DISCLAIMER = (
    "Automated checks find only part of accessibility problems. These results are not a "
    "conformance claim; manual review (screen readers, captions, cognitive load, meaningful "
    "sequence, and more) is still required."
)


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


def render_scan(state: ScanState) -> str:
    lines = [f"CurbCut scan of {state.start_url}  [{scan_status(state)}]", ""]

    planner = "Crawl Planner" if state.plan_origin == "crawl_planner" else "deterministic plan"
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

    lines += ["", DISCLAIMER]
    return "\n".join(lines)
