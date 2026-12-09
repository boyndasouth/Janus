"""arq worker: runs queued scans (SPEC §4, same image as the API, second entrypoint).

    uv run arq janus.worker.WorkerSettings

Lifecycle of one job (job id = scan id):
1. claim: `queued` → `running` (+ started_at, heartbeat). A row that is not queued is skipped,
   so a duplicate delivery never runs a scan twice.
2. run: `run_persisted_scan` (results written after every flow step, evidence uploaded to
   Supabase Storage), with a heartbeat every WORKER_HEARTBEAT_S.
3. finish: completed / partial / failed. A timeout or shutdown cancels the job; the row is
   still marked failed (shielded write) before the cancellation propagates.

Scans are never retried: each run spends LLM quota. If a worker dies mid-scan, arq hands the
job out again after its in-progress lock expires; that second try only marks the scan failed.
On startup the worker also fails `running` scans whose heartbeat went stale and re-enqueues
`queued` scans whose job is missing from Redis (e.g. Redis lost its data).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
from dataclasses import dataclass
from typing import Any

import httpx
from arq import cron
from arq.jobs import Job, JobStatus
from arq.worker import func

from janus.core.config import Settings, assert_production_ready, get_settings
from janus.core.db import PostgresEventSink, create_pool
from janus.core.events import ScanEvent, emit_event, fanout_sink, set_event_sink
from janus.core.failures import WORKER_RESTARTED, WORKER_UNRESPONSIVE
from janus.core.queue import JOB_NAME, redis_settings
from janus.core.repo import mark_failed
from janus.core.retention import purge_anonymous_evidence
from janus.core.storage import StorageError, SupabaseStorage
from janus.scan_runner import run_persisted_scan

log = logging.getLogger("janus.worker")

RESTARTED_MESSAGE = WORKER_RESTARTED.message
STALE_MESSAGE = WORKER_UNRESPONSIVE.message


@dataclass
class WorkerState:
    settings: Settings
    pool: Any
    http: httpx.AsyncClient
    storage: SupabaseStorage | None


def _state(ctx: dict[str, Any]) -> WorkerState:
    return ctx["janus"]


async def _log_sink(event: ScanEvent) -> None:
    if event.type in ("scan.started", "scan.finished", "scan.failed", "persist.failed"):
        log.info("%s %s %s", event.scan_id, event.type, event.payload)


# ---- job -------------------------------------------------------------------------------------


async def claim_scan(pool: Any, scan_id: str) -> dict[str, Any] | None:
    row = await pool.fetchrow(
        """
        update public.scans
           set status = 'running', started_at = now(), heartbeat_at = now()
         where id = $1::uuid and status = 'queued'
        returning start_url, page_budget, rescan_of::text as rescan_of
        """,
        scan_id,
    )
    return dict(row) if row is not None else None


async def revisit_pages(pool: Any, rescan_of: str | None) -> list[str]:
    """The pages a re-scan audits again: those the scan it repeats audited, in order."""
    if rescan_of is None:
        return []
    rows = await pool.fetch(
        """
        select url from public.pages
         where scan_id = $1::uuid and status = 'audited'
         order by page_index
        """,
        rescan_of,
    )
    return [r["url"] for r in rows]


async def _heartbeat(pool: Any, scan_id: str, every_s: float) -> None:
    while True:
        await asyncio.sleep(every_s)
        try:
            await pool.execute(
                "update public.scans set heartbeat_at = now() where id = $1::uuid", scan_id
            )
        except Exception as exc:  # noqa: BLE001 - a missed heartbeat must not stop the scan
            log.warning("heartbeat failed for %s: %s", scan_id, type(exc).__name__)


async def run_scan_job(ctx: dict[str, Any], scan_id: str) -> str:
    state = _state(ctx)
    pool, settings = state.pool, state.settings
    if ctx.get("job_try", 1) > 1:
        # Handed out again after a worker died mid-scan: never re-run (LLM quota).
        if await mark_failed(pool, scan_id, RESTARTED_MESSAGE):
            await emit_event(scan_id, "scan.failed", "flow", WORKER_RESTARTED.payload())
        return "failed"
    row = await claim_scan(pool, scan_id)
    if row is None:
        log.info("scan %s is not queued; skipping", scan_id)
        return "skipped"
    try:
        revisit = await revisit_pages(pool, row["rescan_of"])
    except Exception as exc:  # noqa: BLE001 - the scan still runs, with a new page plan
        log.warning("re-scan pages unavailable for %s: %s", scan_id, type(exc).__name__)
        revisit = []
    beat = asyncio.create_task(_heartbeat(pool, scan_id, settings.worker_heartbeat_s))
    try:
        scan = await run_persisted_scan(
            row["start_url"],
            pool=pool,
            settings=settings,
            scan_id=scan_id,
            page_budget=row["page_budget"],
            store=state.storage,
            revisit=revisit,
        )
    except Exception as exc:  # noqa: BLE001 - the runner already marked the row failed
        log.warning("scan %s failed (%s)", scan_id, type(exc).__name__)  # server log only
        return "failed"
    finally:
        beat.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await beat
        if state.storage is not None:  # uploaded: the local copies are no longer needed
            await asyncio.to_thread(
                shutil.rmtree, settings.evidence_dir / scan_id, ignore_errors=True
            )
    return "partial" if scan.partial_reason or scan.remediation_stopped else "completed"


# ---- startup reconciliation, retention -----------------------------------------------------


async def fail_stale_scans(pool: Any, *, stale_after_s: float) -> list[str]:
    rows = await pool.fetch(
        """
        update public.scans
           set status = 'failed', error = $2, finished_at = now()
         where status = 'running'
           and coalesce(heartbeat_at, started_at, created_at)
               < now() - make_interval(secs => $1)
        returning id::text as id
        """,
        stale_after_s,
        STALE_MESSAGE,
    )
    return [r["id"] for r in rows]


async def requeue_orphans(pool: Any, redis: Any) -> list[str]:
    rows = await pool.fetch("select id::text as id from public.scans where status = 'queued'")
    requeued: list[str] = []
    for r in rows:
        scan_id: str = r["id"]
        if await Job(scan_id, redis).status() == JobStatus.not_found:
            if await redis.enqueue_job(JOB_NAME, scan_id, _job_id=scan_id) is not None:
                requeued.append(scan_id)
    return requeued


async def reconcile(ctx: dict[str, Any]) -> None:
    state = _state(ctx)
    stale = await fail_stale_scans(state.pool, stale_after_s=3 * state.settings.worker_heartbeat_s)
    for scan_id in stale:
        await emit_event(scan_id, "scan.failed", "flow", WORKER_UNRESPONSIVE.payload())
    requeued = await requeue_orphans(state.pool, ctx["redis"])
    if stale or requeued:
        log.warning(
            "reconciled: %d stale running scans failed, %d re-queued", len(stale), len(requeued)
        )


async def purge_evidence(ctx: dict[str, Any]) -> int:
    state = _state(ctx)
    if state.storage is None:
        return 0
    deleted = await purge_anonymous_evidence(
        state.pool, state.storage, days=state.settings.evidence_retention_days_anon
    )
    log.info("evidence retention: %d objects deleted", deleted)
    return deleted


# ---- worker wiring ---------------------------------------------------------------------------


async def open_state(settings: Settings) -> WorkerState:
    pool = await create_pool(settings)  # the worker cannot do anything without the database
    http = httpx.AsyncClient()
    storage: SupabaseStorage | None = None
    if settings.supabase_url and settings.supabase_service_role_key:
        storage = SupabaseStorage(http, settings)
        try:
            await storage.ensure_bucket()
        except (StorageError, httpx.HTTPError) as exc:
            log.error("evidence bucket check failed (%s); uploads may fail", exc)
    return WorkerState(settings=settings, pool=pool, http=http, storage=storage)


def make_startup(settings: Settings) -> Any:
    async def startup(ctx: dict[str, Any]) -> None:
        state = await open_state(settings)
        ctx["janus"] = state
        set_event_sink(fanout_sink(_log_sink, PostgresEventSink(state.pool)))
        await reconcile(ctx)

    return startup


async def shutdown(ctx: dict[str, Any]) -> None:
    set_event_sink(None)
    state: WorkerState | None = ctx.get("janus")
    if state is not None:
        await state.pool.close()
        await state.http.aclose()


def worker_options(settings: Settings) -> dict[str, Any]:
    """arq Worker keyword arguments (used by WorkerSettings and by tests)."""
    job_timeout = settings.max_scan_seconds + settings.job_timeout_grace_s
    return {
        "functions": [
            func(run_scan_job, name=JOB_NAME, timeout=job_timeout, max_tries=2, keep_result=60)
        ],
        "cron_jobs": [cron(purge_evidence, hour={3}, minute={17}, unique=True)],
        "on_startup": make_startup(settings),
        "on_shutdown": shutdown,
        "queue_name": settings.arq_queue_name,
        "max_jobs": settings.worker_max_jobs,
        "job_timeout": job_timeout,
        "poll_delay": settings.arq_poll_delay_s,
        "health_check_interval": settings.worker_health_check_s,
        "keep_result": 60,
        # A cancelled job (timeout, shutdown) is failed, not re-queued: no scan runs twice.
        "retry_jobs": False,
    }


def _worker_settings() -> type:
    settings = get_settings()
    assert_production_ready(settings)
    options = worker_options(settings) | {"redis_settings": redis_settings(settings)}
    return type("WorkerSettings", (), options)


WorkerSettings = _worker_settings() if get_settings().redis_url else None
"""`arq janus.worker.WorkerSettings` (None when REDIS_URL is unset, e.g. in unit tests)."""
