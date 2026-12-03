"""Public reads: share links, example scans, queue depth (SPEC §8)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path

from janus.core import repo
from janus.core.errors import error_responses, not_found
from janus.models.api import QueueStatus, ScanSummary
from janus.routes.access import summarize
from janus.routes.deps import PoolDep, ResourcesDep

router = APIRouter(prefix="/api", tags=["public"])


@router.get("/r/{share_slug}", response_model=ScanSummary, responses=error_responses(404, 503))
async def resolve_share_link(
    share_slug: Annotated[str, Path(min_length=1, max_length=64)],
    pool: PoolDep,
    resources: ResourcesDep,
) -> ScanSummary:
    row = await repo.get_scan_by_slug(pool, share_slug)
    if row is None:
        raise not_found()
    return await summarize(pool, row, resources.settings)


@router.get("/examples", response_model=list[ScanSummary], responses=error_responses(503))
async def examples(pool: PoolDep, resources: ResourcesDep) -> list[ScanSummary]:
    rows = await repo.example_scans(pool)
    return [await summarize(pool, row, resources.settings) for row in rows]


@router.get("/queue", response_model=QueueStatus, responses=error_responses(503))
async def queue(pool: PoolDep, resources: ResourcesDep) -> QueueStatus:
    snapshot = await repo.queue_snapshot(pool)
    return QueueStatus(
        queued=snapshot.queued,
        running=snapshot.running,
        max_concurrent=resources.settings.worker_max_jobs,
        poll_delay_s=resources.settings.arq_poll_delay_s,
    )
