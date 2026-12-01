"""CurbCut CLI.

    python -m curbcut.cli raw <url> [--json] [--max-tabs N]

`raw` runs the deterministic tools (SSRF validation, axe, aria snapshot, keyboard walk) on one
page and prints the raw findings. No LLMs. `scan` (full agent pipeline) arrives in Milestone 2.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from typing import TextIO

from pydantic import BaseModel, ConfigDict

from curbcut.core.config import Settings, get_settings
from curbcut.core.events import EventSink, ScanEvent, emit_event, set_event_sink
from curbcut.core.ssrf import UrlRejectedError
from curbcut.models.aria import AriaSnapshotResult
from curbcut.models.axe import AxeResult
from curbcut.models.keyboard import KeyboardWalkResult
from curbcut.tools.aria import aria_snapshot
from curbcut.tools.axe import run_axe
from curbcut.tools.browser import launch_browser, open_page
from curbcut.tools.keyboard import keyboard_walk

DISCLAIMER = (
    "Automated checks find only part of accessibility problems. These results are not a "
    "conformance claim; manual review (screen readers, captions, cognitive load, meaningful "
    "sequence, and more) is still required."
)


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="curbcut")
    sub = parser.add_subparsers(dest="command", required=True)
    raw = sub.add_parser("raw", help="Run deterministic checks on one page (no LLM).")
    raw.add_argument("url")
    raw.add_argument("--json", action="store_true", help="Print the full RawReport as JSON.")
    raw.add_argument("--max-tabs", type=int, default=None)
    raw.add_argument("--quiet", action="store_true", help="Do not print progress events.")
    args = parser.parse_args(argv)

    if not args.quiet:
        set_event_sink(_stderr_sink(sys.stderr))
    try:
        report = asyncio.run(
            raw_audit(
                args.url,
                settings=get_settings(),
                scan_id=str(uuid.uuid4()),
                max_tabs=args.max_tabs,
            )
        )
    except UrlRejectedError as exc:
        print(f"error: {exc.code}: {exc.message}", file=sys.stderr)
        return 2
    finally:
        set_event_sink(None)
    print(report.model_dump_json(indent=2) if args.json else render(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
