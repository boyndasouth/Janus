"""GET /api/scans/{id}/events: the live progress stream (see core/sse.py)."""

from __future__ import annotations

import json
from typing import Annotated, Any

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import StreamingResponse

from janus.core.errors import error_responses
from janus.core.sse import EventRow, parse_cursor, sse_stream
from janus.models.events import ScanEventFrame
from janus.routes.access import ReadableScan
from janus.routes.deps import PoolDep, ResourcesDep

router = APIRouter(prefix="/api/scans", tags=["scans"])


@router.get(
    "/{scan_id}/events",
    response_class=StreamingResponse,
    responses={
        200: {
            "model": ScanEventFrame,
            "description": (
                "text/event-stream. Each `scan_event` frame's data is one event, a union "
                "discriminated by `type` (payload schemas in models/events.py); the "
                "stream closes with an `end` event once the scan has a final status. Reconnect "
                "with Last-Event-ID to resume."
            ),
            "content": {"text/event-stream": {}},
        },
        **error_responses(401, 404, 422, 503),
    },
)
async def scan_events(
    scan: ReadableScan,
    request: Request,
    pool: PoolDep,
    resources: ResourcesDep,
    since_id: Annotated[int | None, Query(ge=0)] = None,
    last_event_id: Annotated[str | None, Header(max_length=32)] = None,
) -> StreamingResponse:
    settings = resources.settings
    scan_id: str = scan["id"]

    async def fetch_rows(cursor: int, limit: int) -> list[EventRow]:
        rows = await pool.fetch(
            """
            select id, ts, type, agent, payload from public.scan_events
             where scan_id = $1::uuid and id > $2
             order by id
             limit $3
            """,
            scan_id,
            cursor,
            limit,
        )
        return [_row(r) for r in rows]

    async def fetch_status() -> str | None:
        status: str | None = await pool.fetchval(
            "select status from public.scans where id = $1::uuid", scan_id
        )
        return status

    stream = sse_stream(
        fetch_rows=fetch_rows,
        fetch_status=fetch_status,
        disconnected=request.is_disconnected,
        cursor=parse_cursor(last_event_id, since_id),
        poll_s=settings.sse_poll_s,
        heartbeat_s=settings.sse_heartbeat_s,
        max_s=settings.sse_max_seconds,
        batch=settings.sse_batch_size,
    )
    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _row(record: Any) -> EventRow:
    payload = record["payload"]
    return EventRow(
        id=record["id"],
        ts=record["ts"],
        type=record["type"],
        agent=record["agent"],
        payload=json.loads(payload) if isinstance(payload, str) else payload,
    )
