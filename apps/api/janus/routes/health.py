"""Liveness plus dependency checks. Always 200 while the process is up (liveness), with the
DB/Redis state in the body so a degraded dependency is visible without restarts."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter

from janus.models.api import ComponentStatus, Health
from janus.routes.deps import ResourcesDep

router = APIRouter(tags=["health"])
log = logging.getLogger(__name__)
_CHECK_TIMEOUT_S = 3.0
_DB_CHECK = "select exists (select 1 from public.scans limit 1)"


async def _check(target: Any, what: str) -> ComponentStatus:
    if target is None:
        return "not_configured"
    try:
        if what == "db":
            # a real table read, so the daily keepalive counts as database activity
            # (free Supabase projects pause after a week without it)
            await asyncio.wait_for(target.fetchval(_DB_CHECK), _CHECK_TIMEOUT_S)
        else:
            await asyncio.wait_for(target.ping(), _CHECK_TIMEOUT_S)
    except Exception as exc:  # noqa: BLE001 - any failure means "down" for a health probe
        log.warning("health: %s check failed (%s)", what, type(exc).__name__)
        return "down"
    return "ok"


@router.get("/healthz", response_model=Health)
async def healthz(resources: ResourcesDep) -> Health:
    db, redis = await asyncio.gather(_check(resources.pool, "db"), _check(resources.redis, "redis"))
    status = "ok" if "down" not in (db, redis) else "degraded"
    return Health(status=status, db=db, redis=redis)
