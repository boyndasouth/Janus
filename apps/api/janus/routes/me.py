"""Signed-in user's scan history (SPEC §8), newest first, keyset-paginated by created_at."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query

from janus.core import repo
from janus.core.errors import error_responses
from janus.models.api import ScanPage
from janus.routes.access import summarize
from janus.routes.deps import PoolDep, RequiredUser, ResourcesDep

router = APIRouter(prefix="/api/me", tags=["me"])


@router.get("/scans", response_model=ScanPage, responses=error_responses(401, 422, 503))
async def my_scans(
    user: RequiredUser,
    pool: PoolDep,
    resources: ResourcesDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    before: Annotated[datetime | None, Query()] = None,
) -> ScanPage:
    rows = await repo.user_scans(pool, user_id=user.id, limit=limit + 1, before=before)
    items = [await summarize(pool, row, resources.settings) for row in rows[:limit]]
    next_before = items[-1].created_at if len(rows) > limit and items else None
    return ScanPage(items=items, next_before=next_before)
