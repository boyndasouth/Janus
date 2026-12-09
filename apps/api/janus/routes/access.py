"""Who may read a scan (SPEC §7): its signed-in owner, or anyone holding its share slug. A scan
that exists but is not readable looks exactly like one that does not exist (404)."""

from __future__ import annotations

import secrets
import uuid
from typing import Annotated, Any

from fastapi import Depends, Header, Path, Query

from janus.core import repo
from janus.core.auth import AuthUser
from janus.core.config import Settings
from janus.core.errors import not_found
from janus.models.api import ScanSummary
from janus.routes.deps import OptionalUser, PoolDep


def can_read(row: dict[str, Any], user: AuthUser | None, slug: str | None) -> bool:
    if user is not None and row["user_id"] is not None and row["user_id"] == user.id:
        return True
    return slug is not None and secrets.compare_digest(slug, row["share_slug"])


async def readable_scan(
    pool: PoolDep,
    user: OptionalUser,
    scan_id: Annotated[uuid.UUID, Path(description="Scan id")],
    slug: Annotated[
        str | None,
        Query(max_length=64, description="Share slug (EventSource cannot send headers)"),
    ] = None,
    x_share_slug: Annotated[str | None, Header(max_length=64)] = None,
) -> dict[str, Any]:
    row = await repo.get_scan(pool, str(scan_id))
    if row is None or not can_read(row, user, x_share_slug or slug):
        raise not_found()
    return row


ReadableScan = Annotated[dict[str, Any], Depends(readable_scan)]


async def summarize(pool: Any, row: dict[str, Any], settings: Settings) -> ScanSummary:
    position: int | None = None
    eta: int | None = None
    if row["status"] == "queued":
        position = await repo.queue_position(pool, created_at=row["created_at"])
        snapshot = await repo.queue_snapshot(pool)
        eta = repo.estimate_start_seconds(
            position=position,
            snapshot=snapshot,
            slots=settings.worker_max_jobs,
            default_duration_s=settings.max_scan_seconds,
            poll_delay_s=settings.arq_poll_delay_s,
        )
    fields = {k: row[k] for k in ScanSummary.model_fields if k in row}
    return ScanSummary(
        **fields,
        queue_position=position,
        estimated_start_seconds=eta,
        comparable=bool(row.get("findings_recorded")),
    )
