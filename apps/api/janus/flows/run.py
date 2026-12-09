"""run_scan: wire settings, LLM, browser and events into one ScanFlow run (used by the CLI;
the arq worker in Milestone 4 will call the same function)."""

from __future__ import annotations

import logging
import time
import uuid
from typing import cast

from janus.agents.crews import Agents
from janus.core import tracing
from janus.core.config import Settings
from janus.core.events import emit_event
from janus.core.failures import AI_DISABLED, NO_LLM, ScanFailure, describe_failure
from janus.core.persist import NullRecorder, ScanRecorder
from janus.core.ssrf import Resolver, UrlRejectedError, system_resolver, validate_url
from janus.flows.scan_flow import ScanDeps, ScanFlow, origin_of
from janus.llm.cassette import Cassette
from janus.llm.client import CompletionRouter, EmitFn, RoutedLLM
from janus.llm.ledger import TokenLedger
from janus.llm.router import build_router
from janus.models.scan import ScanState
from janus.tools.browser import launch_browser

log = logging.getLogger(__name__)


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
    recorder: ScanRecorder | None = None,
    revisit: list[str] | None = None,
) -> ScanState:
    """Audit `url` (up to `page_budget` pages), fix and verify the selected issues (unless
    `fix` is False), and report. `revisit`: a re-scan's pages (those of the scan it repeats),
    used instead of a new crawl plan. Raises UrlRejectedError."""
    scan_id = scan_id or str(uuid.uuid4())
    try:
        await validate_url(url, settings=settings, resolver=resolver)
    except UrlRejectedError as exc:
        await emit(scan_id, "scan.failed", "flow", describe_failure(exc).payload())
        raise
    ledger = TokenLedger(
        max_tokens=settings.max_tokens_per_scan,
        max_seconds=settings.max_scan_seconds,
        max_requests=settings.max_llm_requests_per_scan,
    )

    agents: Agents | None = None
    no_llm: ScanFailure | None = None
    if not use_llm:
        no_llm = AI_DISABLED
    elif not settings.llm_primary_model:
        no_llm = NO_LLM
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

    tracing.configure(settings)
    with tracing.scan_trace(
        scan_id, {"janus.scan.page_budget": page_budget, "janus.scan.ai": agents is not None}
    ) as root:
        try:
            state = await _run_flow(
                url, settings=settings, page_budget=page_budget, scan_id=scan_id, emit=emit,
                agents=agents, no_llm=no_llm, fix=fix, ledger=ledger, resolver=resolver,
                recorder=recorder, revisit=revisit or [],
            )  # fmt: skip
        except Exception as exc:
            tracing.fail(root, describe_failure(exc).code)
            raise
        finally:
            usage = ledger.snapshot().total
            tracing.set_attributes(
                root,
                {
                    "janus.scan.requests": usage.requests,
                    "janus.scan.tokens": usage.total_tokens,
                    "janus.scan.cost_usd": round(usage.cost_usd, 6),
                },
            )
        tracing.set_attributes(
            root,
            {
                "janus.scan.status": scan_status(state),
                "janus.scan.pages": len(state.pages),
                "janus.scan.clusters": len(state.clusters),
                "janus.scan.verified": sum(
                    i.status == "verified" for i in state.remediation.values()
                ),
            },
        )
    tracing.flush()
    return state


async def _run_flow(
    url: str,
    *,
    settings: Settings,
    page_budget: int,
    scan_id: str,
    emit: EmitFn,
    agents: Agents | None,
    no_llm: ScanFailure | None,
    fix: bool,
    ledger: TokenLedger,
    resolver: Resolver,
    recorder: ScanRecorder | None,
    revisit: list[str],
) -> ScanState:
    started = time.monotonic()
    await emit(
        scan_id,
        "scan.started",
        "flow",
        {"url": url, "page_budget": page_budget, "ai": agents is not None},
    )
    if no_llm is not None:
        await emit(scan_id, "ai.unavailable", "flow", no_llm.payload())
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
                    recorder=recorder or NullRecorder(),
                )
            )
            await flow.kickoff_async(  # pyright: ignore[reportUnknownMemberType]
                inputs={
                    "scan_id": scan_id,
                    "start_url": url,
                    "page_budget": page_budget,
                    "ai_unavailable": no_llm is not None,
                    "ai_unavailable_reason": no_llm.message if no_llm else None,
                    "fix_enabled": fix,
                    "revisit": revisit,
                }
            )
    except Exception as exc:
        # Full exception server-side only; readers of the event get a code + plain message.
        log.exception("scan %s failed", scan_id)
        await emit(scan_id, "scan.failed", "flow", describe_failure(exc).payload())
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
