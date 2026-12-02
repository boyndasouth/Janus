"""CurbCut CLI.

    python -m curbcut.cli raw <url> [--json] [--max-tabs N]
    python -m curbcut.cli scan <url> [--pages N] [--json] [--no-llm]
    python -m curbcut.cli llm-check [--only TEXT]

`raw` runs the deterministic tools (SSRF validation, axe, aria snapshot, keyboard walk) on one
page and prints the raw findings. No LLMs.
`scan` runs the ScanFlow (crawl plan, detection, specialists, clustering, triage) and prints the
ranked issue clusters plus LLM usage per provider and per agent.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from typing import TextIO

from pydantic import BaseModel, ConfigDict

from curbcut.core.config import Settings, get_settings
from curbcut.core.db import PostgresEventSink, create_pool, create_scan, finish_scan
from curbcut.core.events import EventSink, ScanEvent, emit_event, fanout_sink, set_event_sink
from curbcut.core.ssrf import UrlRejectedError
from curbcut.flows.run import run_scan, scan_status
from curbcut.llm.smoke import check_models, render_checks
from curbcut.models.aria import AriaSnapshotResult
from curbcut.models.axe import AxeResult
from curbcut.models.keyboard import KeyboardWalkResult
from curbcut.models.scan import ScanState
from curbcut.render import DISCLAIMER, render_scan
from curbcut.tools.aria import aria_snapshot
from curbcut.tools.axe import run_axe
from curbcut.tools.browser import launch_browser, open_page
from curbcut.tools.keyboard import keyboard_walk

__all__ = ["DISCLAIMER", "main", "raw_audit", "render"]


class RawReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    url: str
    final_url: str
    blocked_requests: list[str]
    axe: AxeResult
    aria: AriaSnapshotResult
    keyboard: KeyboardWalkResult


async def raw_audit(
    url: str, *, settings: Settings, scan_id: str, max_tabs: int | None = None
) -> RawReport:
    async with launch_browser() as browser:
        async with open_page(url, browser=browser, settings=settings) as session:
            page = session.page
            await emit_event(scan_id, "tool.started", "auditor", {"tool": "run_axe"})
            axe = await run_axe(page, settings=settings)
            await emit_event(
                scan_id,
                "tool.finished",
                "auditor",
                {"tool": "run_axe", "violations": len(axe.violations)},
            )
            await emit_event(scan_id, "tool.started", "screen_reader", {"tool": "aria_snapshot"})
            aria = await aria_snapshot(page, settings=settings)
            await emit_event(
                scan_id,
                "tool.finished",
                "screen_reader",
                {"tool": "aria_snapshot", "issues": len(aria.issues)},
            )
            await emit_event(scan_id, "tool.started", "keyboard", {"tool": "keyboard_walk"})
            keyboard = await keyboard_walk(page, settings=settings, max_tabs=max_tabs)
            await emit_event(
                scan_id,
                "tool.finished",
                "keyboard",
                {"tool": "keyboard_walk", "issues": len(keyboard.issues)},
            )
            return RawReport(
                url=url,
                final_url=session.start.url,
                blocked_requests=list(session.blocked_requests),
                axe=axe,
                aria=aria,
                keyboard=keyboard,
            )


def render(report: RawReport) -> str:
    lines = [f"CurbCut raw findings for {report.final_url}", ""]
    a = report.axe
    lines.append(
        f"== axe-core {a.axe_version}: {len(a.violations)} violation rule(s), "
        f"{len(a.incomplete)} need review, {a.passes_count} passed =="
    )
    for v in a.violations:
        sc = ", ".join(v.wcag_sc) or "best practice"
        lines.append(f"  [{v.impact or '-'}] {v.rule_id} ({sc}): {v.help}")
        for n in v.nodes:
            lines.append(f"      {' '.join(n.target)}")
    for v in a.incomplete:
        lines.append(f"  [needs review] {v.rule_id}: {v.help}")

    ar = report.aria
    lines += [
        "",
        f"== aria snapshot: {len(ar.headings)} heading(s), "
        f"landmarks: {', '.join(lm.role for lm in ar.landmarks) or 'none'} ==",
    ]
    for i in ar.issues:
        sc = ", ".join(i.wcag_sc) or "best practice"
        lines.append(f"  [{i.confidence}] {i.kind} ({sc}): {i.detail}")

    k = report.keyboard
    lines += ["", f"== keyboard walk: {len(k.stops)} focus stop(s), ended by {k.ended_by} =="]
    for s in k.stops:
        vis = {True: "visible", False: "INVISIBLE", None: "unknown"}[s.focus_visible]
        lines.append(f"  {s.index + 1:>2}. {s.selector}  '{s.name}'  focus {vis}")
    for i in k.issues:
        lines.append(f"  [{i.confidence}] {i.kind} ({', '.join(i.wcag_sc)}): {i.detail}")
        lines.append(f"      {', '.join(i.selectors)}")

    if report.blocked_requests:
        lines += ["", "== requests blocked by SSRF guard =="]
        lines += [f"  {b}" for b in report.blocked_requests]
    lines += ["", DISCLAIMER]
    return "\n".join(lines)


def _stderr_sink(stream: TextIO) -> EventSink:
    async def sink(event: ScanEvent) -> None:
        print(f"[{event.agent}] {event.type} {event.payload}", file=stream)

    return sink


async def scan_command(
    url: str,
    *,
    settings: Settings,
    page_budget: int,
    scan_id: str,
    use_llm: bool,
    progress: EventSink | None,
    fix: bool = True,
) -> ScanState:
    """run_scan, plus the scans row and scan_events rows when DATABASE_URL is set."""
    sinks = [progress] if progress else []
    if not settings.database_url:
        set_event_sink(fanout_sink(*sinks) if sinks else None)
        return await run_scan(
            url,
            settings=settings,
            page_budget=page_budget,
            scan_id=scan_id,
            use_llm=use_llm,
            fix=fix,
        )
    pool = await create_pool(settings)
    try:
        await create_scan(pool, scan_id=scan_id, start_url=url, page_budget=page_budget)
        set_event_sink(fanout_sink(*sinks, PostgresEventSink(pool)))
        try:
            state = await run_scan(
                url,
                settings=settings,
                page_budget=page_budget,
                scan_id=scan_id,
                use_llm=use_llm,
                fix=fix,
            )
        except Exception as exc:
            await finish_scan(
                pool, scan_id=scan_id, status="failed", error=f"{type(exc).__name__}: {exc}"[:500]
            )
            raise
        usage = state.usage
        await finish_scan(
            pool,
            scan_id=scan_id,
            status="partial" if scan_status(state) == "partial" else "completed",
            tokens_used=state.tokens_used,
            cost_estimate_usd=usage.total.cost_usd if usage else 0.0,
        )
        return state
    finally:
        set_event_sink(None)
        await pool.close()


def main(argv: list[str] | None = None) -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(prog="curbcut")
    sub = parser.add_subparsers(dest="command", required=True)
    raw = sub.add_parser("raw", help="Run deterministic checks on one page (no LLM).")
    raw.add_argument("url")
    raw.add_argument("--json", action="store_true", help="Print the full RawReport as JSON.")
    raw.add_argument("--max-tabs", type=int, default=None)
    raw.add_argument("--quiet", action="store_true", help="Do not print progress events.")
    scan = sub.add_parser("scan", help="Audit, fix, verify and report.")
    scan.add_argument("url")
    scan.add_argument(
        "--pages",
        type=int,
        default=2,
        help=f"Page budget, 1-{settings.page_budget_auth} (default 2).",
    )
    scan.add_argument("--json", action="store_true", help="Print the full scan state as JSON.")
    scan.add_argument("--no-llm", action="store_true", help="Deterministic checks only.")
    scan.add_argument(
        "--no-fix", action="store_true", help="Stop after triage (no fixes; template report)."
    )
    scan.add_argument("--quiet", action="store_true", help="Do not print progress events.")
    check = sub.add_parser("llm-check", help="1-token smoke test of every configured model.")
    check.add_argument("--only", help="Check only models whose name contains this text.")
    args = parser.parse_args(argv)

    if args.command == "llm-check":
        checks = asyncio.run(check_models(settings, only=args.only))
        print(render_checks(checks))
        return 0 if all(c.ok for c in checks) else 1

    if args.command == "scan" and not 1 <= args.pages <= settings.page_budget_auth:
        parser.error(f"--pages must be between 1 and {settings.page_budget_auth}")
    progress = None if args.quiet else _stderr_sink(sys.stderr)
    set_event_sink(progress)
    scan_id = str(uuid.uuid4())
    try:
        if args.command == "raw":
            report = asyncio.run(
                raw_audit(args.url, settings=settings, scan_id=scan_id, max_tabs=args.max_tabs)
            )
            print(report.model_dump_json(indent=2) if args.json else render(report))
        else:
            state = asyncio.run(
                scan_command(
                    args.url,
                    settings=settings,
                    page_budget=args.pages,
                    scan_id=scan_id,
                    use_llm=not args.no_llm,
                    progress=progress,
                    fix=not args.no_fix,
                )
            )
            print(
                state.model_dump_json(indent=2)
                if args.json
                else render_scan(state, max_attempts=1 + settings.fix_max_retries)
            )
            if state.quota_exhausted:
                print(
                    "STOPPED: every model in an LLM chain is out of daily quota (providers: "
                    + ", ".join(sorted(state.quota_exhausted))
                    + "). No further LLM calls were made in this scan.",
                    file=sys.stderr,
                )
                return 3
    except UrlRejectedError as exc:
        print(f"error: {exc.code}: {exc.message}", file=sys.stderr)
        return 2
    finally:
        set_event_sink(None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
