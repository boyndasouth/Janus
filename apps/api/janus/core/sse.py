"""Server-sent events for a scan's progress: tail `scan_events` with an id cursor (SPEC §4).

Frames:
    retry: 3000                         first frame: reconnect delay hint
    id: <id> / event: scan_event / data: <json>   one per scan_events row
    : ping                              comment every heartbeat_s while idle (keeps proxies open)
    event: end / data: {"status": ...}  the scan reached a final status; nothing more will come

The stream ends on the scan's final *row status*, not on the `scan.finished` event: the worker
writes its last results and the status right after that event, so a client that sees `end` can
fetch the finished scan immediately. Events are all written before the status changes, so one
more read after a final status drains them. Reconnect with `Last-Event-ID` to resume.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

FINAL_STATUSES = frozenset({"completed", "failed", "partial"})
RETRY_MS = 3000


@dataclass(frozen=True)
class EventRow:
    id: int
    ts: datetime
    type: str
    agent: str
    payload: dict[str, Any]


FetchRows = Callable[[int, int], Awaitable[list[EventRow]]]
FetchStatus = Callable[[], Awaitable[str | None]]
Disconnected = Callable[[], Awaitable[bool]]


def event_frame(row: EventRow) -> str:
    data = json.dumps(
        {
            "id": row.id,
            "ts": row.ts.isoformat(),
            "type": row.type,
            "agent": row.agent,
            "payload": row.payload,
        },
        separators=(",", ":"),
        default=str,
    )
    return f"id: {row.id}\nevent: scan_event\ndata: {data}\n\n"


def end_frame(status: str | None) -> str:
    return f"event: end\ndata: {json.dumps({'status': status})}\n\n"


async def sse_stream(
    *,
    fetch_rows: FetchRows,
    fetch_status: FetchStatus,
    disconnected: Disconnected,
    cursor: int,
    poll_s: float,
    heartbeat_s: float,
    max_s: float,
    batch: int,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> AsyncIterator[str]:
    yield f"retry: {RETRY_MS}\n\n"
    started = last_sent = clock()
    while True:
        if await disconnected():
            return
        rows = await fetch_rows(cursor, batch)
        for row in rows:
            cursor = row.id
            yield event_frame(row)
        if rows:
            last_sent = clock()
        if len(rows) >= batch:
            continue  # more are waiting: read again right away
        status = await fetch_status()
        if status is None or status in FINAL_STATUSES:
            for row in await fetch_rows(cursor, batch * 10):  # drain anything written meanwhile
                cursor = row.id
                yield event_frame(row)
            yield end_frame(status)
            return
        if clock() - started >= max_s:
            return  # the client reconnects with Last-Event-ID
        if clock() - last_sent >= heartbeat_s:
            yield ": ping\n\n"
            last_sent = clock()
        await sleep(poll_s)


def parse_cursor(last_event_id: str | None, since_id: int | None) -> int:
    """Resume point: the larger of Last-Event-ID (reconnects) and ?since_id= (first connect)."""
    cursor = since_id or 0
    if last_event_id:
        try:
            cursor = max(cursor, int(last_event_id.strip()))
        except ValueError:
            pass  # a malformed header restarts from since_id
    return max(0, cursor)
