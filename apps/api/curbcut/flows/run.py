"""run_scan: wire settings, LLM, browser and events into one ScanFlow run (used by the CLI;
the arq worker in Milestone 4 will call the same function)."""

from __future__ import annotations

import time
import uuid
from typing import cast

from curbcut.agents.crews import Agents
from curbcut.core.config import Settings
from curbcut.core.events import emit_event
from curbcut.core.ssrf import Resolver, system_resolver, validate_url
from curbcut.flows.scan_flow import ScanDeps, ScanFlow, origin_of
from curbcut.llm.cassette import Cassette
from curbcut.llm.client import CompletionRouter, EmitFn, RoutedLLM
from curbcut.llm.ledger import TokenLedger
from curbcut.llm.router import build_router
from curbcut.models.scan import ScanState
from curbcut.tools.browser import launch_browser


def scan_status(state: ScanState) -> str:
    not_audited = any(p.status == "not_audited" for p in state.pages)
    stopped = state.partial_reason or state.remediation_stopped
    return "partial" if stopped or not_audited else "completed"


async def run_scan(
    url: str,
    *,
    settings: Settings,
    page_budget: int,
    scan_id: str | None = None,
    emit: EmitFn = emit_event,
    use_llm: bool = True,
    fix: bool = True,
    router: CompletionRouter | None = None,
    resolver: Resolver = system_resolver,
) -> ScanState:
    """Audit `url` (up to `page_budget` pages), fix and verify the selected issues (unless
    `fix` is False), and report. Raises UrlRejectedError."""
    scan_id = scan_id or str(uuid.uuid4())
    await validate_url(url, settings=settings, resolver=resolver)
    ledger = TokenLedger(
        max_tokens=settings.max_tokens_per_scan,
        max_seconds=settings.max_scan_seconds,
        max_requests=settings.max_llm_requests_per_scan,
    )

    agents: Agents | None = None
    no_llm_reason: str | None = None
    if not use_llm:
        no_llm_reason = "AI analysis disabled for this scan"
    elif not settings.llm_primary_model:
        no_llm_reason = "no LLM configured (LLM_PRIMARY_MODEL is empty)"
    else:
        cassette: Cassette | None = None
        if settings.llm_cassette_mode != "off":
            cassette = Cassette(settings.llm_cassette_dir, settings.llm_cassette_mode)
            cassette.add_replacement(origin_of(url), "<origin>")
        llm = RoutedLLM(
            router=router or cast(CompletionRouter, build_router(settings)),
            settings=settings,
            ledger=ledger,
            scan_id=scan_id,
            cassette=cassette,
            emit=emit,
        )
        agents = Agents(llm, settings=settings, scan_id=scan_id, emit=emit)

    started = time.monotonic()
    await emit(
        scan_id,
        "scan.started",
        "flow",
        {"url": url, "page_budget": page_budget, "ai": agents is not None},
    )
    if no_llm_reason:
        await emit(scan_id, "ai.unavailable", "flow", {"reason": no_llm_reason})
    try:
        async with launch_browser() as browser:
            flow = ScanFlow(suppress_flow_events=True).bind(
                ScanDeps(
                    settings=settings,
                    browser=browser,
                    ledger=ledger,
                    emit=emit,
                    agents=agents,
                    resolver=resolver,
                )
            )
            await flow.kickoff_async(  # pyright: ignore[reportUnknownMemberType]
                inputs={
                    "scan_id": scan_id,
                    "start_url": url,
                    "page_budget": page_budget,
                    "ai_unavailable": no_llm_reason is not None,
                    "ai_unavailable_reason": no_llm_reason,
                    "fix_enabled": fix,
                }
            )
    except Exception as exc:
        await emit(
            scan_id, "scan.failed", "flow", {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}
        )
        raise
    state = flow.state
    await emit(
        scan_id,
        "scan.finished",
        "flow",
        {
            "status": scan_status(state),
            "pages": len(state.pages),
            "clusters": len(state.clusters),
            "selected": sum(t.selected for t in state.triaged),
            "verified": sum(i.status == "verified" for i in state.remediation.values()),
            "score_before": state.score_before,
            "score_after": state.score_after,
            "tokens": state.tokens_used,
            "seconds": round(time.monotonic() - started, 1),
        },
    )
    return state
