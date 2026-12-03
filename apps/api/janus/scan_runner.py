"""run_scan plus persistence: the path both the CLI (`cli scan` with DATABASE_URL) and the arq
worker use. The scans row must already exist (`core/db.create_scan`); events go wherever the
process-wide event sink points (the caller sets it)."""

from __future__ import annotations

import asyncio

import asyncpg  # pyright: ignore[reportMissingTypeStubs]

from janus.core.config import Settings
from janus.core.db import finish_scan
from janus.core.events import emit_event
from janus.core.persist import EvidenceStore, PostgresRecorder
from janus.core.ssrf import Resolver, UrlRejectedError, system_resolver
from janus.flows.run import run_scan, scan_status
from janus.llm.client import EmitFn
from janus.models.scan import ScanState

STOPPED_MESSAGE = "scan was stopped before it finished (job timeout or worker shutdown)"


def failure_message(exc: BaseException) -> str:
    """The `error` stored on a failed scan. Shown to anyone who can read the scan, so it never
    carries exception text from inside the system (that goes to logs and the scan.failed
    event); a rejected URL says why."""
    if isinstance(exc, asyncio.CancelledError):
        return STOPPED_MESSAGE
    if isinstance(exc, UrlRejectedError):
        return f"The URL cannot be scanned: {exc.message}"[:500]
    return f"The scan failed unexpectedly ({type(exc).__name__})."


async def run_persisted_scan(
    url: str,
    *,
    pool: asyncpg.Pool,
    settings: Settings,
    scan_id: str,
    page_budget: int,
    use_llm: bool = True,
    fix: bool = True,
    store: EvidenceStore | None = None,
    emit: EmitFn = emit_event,
    resolver: Resolver = system_resolver,
) -> ScanState:
    """Run the scan, persisting results after every flow step and once more at the end, then
    set the final status. On any failure (including cancellation) the row is marked failed
    before the exception propagates."""
    recorder = PostgresRecorder(pool, store=store, emit=emit)
    try:
        state = await run_scan(
            url,
            settings=settings,
            page_budget=page_budget,
            scan_id=scan_id,
            emit=emit,
            use_llm=use_llm,
            fix=fix,
            resolver=resolver,
            recorder=recorder,
        )
        await recorder.sync(state, "final")
    except BaseException as exc:
        # Shielded: a cancelled job must still leave a finished row behind.
        await asyncio.shield(
            finish_scan(pool, scan_id=scan_id, status="failed", error=failure_message(exc))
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
