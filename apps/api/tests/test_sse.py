"""SSE progress stream: the generator (fake clock, no I/O) and the endpoint on test-db
(Last-Event-ID resume, live tailing, access rules)."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import pytest

from janus.core.db import PostgresEventSink, create_scan, finish_scan
from janus.core.events import ScanEvent
from janus.core.sse import EventRow, end_frame, event_frame, parse_cursor, sse_stream
from tests.api_support import api_settings, app_with, client_for, make_resources

# ---- generator -------------------------------------------------------------------------------


def row(i: int, type_: str = "tool.finished") -> EventRow:
    return EventRow(id=i, ts=datetime(2026, 12, 2, tzinfo=UTC), type=type_, agent="a", payload={})


class Feed:
    """Scripted scan_events + status, with a fake clock advanced by sleep()."""

    def __init__(self, rows: list[EventRow], statuses: Sequence[str | None]) -> None:
        self.rows = rows
        self.statuses = list(statuses)
        self.now = 0.0
        self.sleeps = 0
        self.gone = False

    async def fetch_rows(self, cursor: int, limit: int) -> list[EventRow]:
        return [r for r in self.rows if r.id > cursor][:limit]

    async def fetch_status(self) -> str | None:
        return self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]

    async def disconnected(self) -> bool:
        return self.gone

    async def sleep(self, s: float) -> None:
        self.sleeps += 1
        self.now += s

    def stream(self, cursor: int = 0, **over: Any) -> Any:
        options: dict[str, Any] = {
            "poll_s": 1.0, "heartbeat_s": 15.0, "max_s": 900.0, "batch": 200,
        } | over  # fmt: skip
        return sse_stream(
            fetch_rows=self.fetch_rows, fetch_status=self.fetch_status,
            disconnected=self.disconnected, cursor=cursor, clock=lambda: self.now,
            sleep=self.sleep, **options,
        )  # fmt: skip


async def collect(stream: Any, limit: int = 1000) -> list[str]:
    out: list[str] = []
    async for frame in stream:
        out.append(frame)
        if len(out) >= limit:
            break
    return out


async def test_sends_events_then_ends_on_final_status() -> None:
    feed = Feed([row(1), row(2), row(3, "scan.finished")], ["running", "completed"])
    frames = await collect(feed.stream())
    assert frames[0] == "retry: 3000\n\n"
    assert frames[1:4] == [
        event_frame(row(1)),
        event_frame(row(2)),
        event_frame(row(3, "scan.finished")),
    ]
    assert frames[-1] == end_frame("completed")
    # scan.finished alone does not end the stream: the status was still running once.
    assert feed.sleeps == 1


async def test_resumes_after_the_cursor() -> None:
    feed = Feed([row(1), row(2), row(3)], ["completed"])
    frames = await collect(feed.stream(cursor=2))
    assert [f for f in frames if f.startswith("id:")] == [event_frame(row(3))]


async def test_heartbeat_while_idle() -> None:
    feed = Feed([], ["running"] * 40 + ["completed"])
    frames = await collect(feed.stream(heartbeat_s=15.0, poll_s=1.0))
    assert frames.count(": ping\n\n") == 2  # at 15 s and 30 s of silence
    assert frames[-1] == end_frame("completed")


async def test_full_batch_is_reread_without_waiting() -> None:
    feed = Feed([row(i) for i in range(1, 8)], ["completed"])
    frames = await collect(feed.stream(batch=3))
    assert len([f for f in frames if f.startswith("id:")]) == 7
    assert feed.sleeps == 0


async def test_rows_written_with_the_final_status_are_drained() -> None:
    feed = Feed([row(1)], ["completed"])
    original = feed.fetch_status

    async def status_then_late_row() -> str | None:
        feed.rows.append(row(2, "scan.finished"))  # committed just before the status
        return await original()

    feed.fetch_status = status_then_late_row  # type: ignore[method-assign]
    frames = await collect(feed.stream())
    assert event_frame(row(2, "scan.finished")) in frames
    assert frames[-1] == end_frame("completed")


async def test_max_duration_closes_without_end() -> None:
    feed = Feed([], ["running"])
    frames = await collect(feed.stream(max_s=5.0))
    assert end_frame("running") not in frames and feed.now >= 5.0


async def test_stops_when_the_client_disconnects() -> None:
    feed = Feed([row(1)], ["running"])
    stream = feed.stream()
    assert await anext(stream) == "retry: 3000\n\n"
    assert await anext(stream) == event_frame(row(1))
    feed.gone = True
    assert await collect(stream) == []  # one poll wait, then it notices and stops
    assert feed.sleeps == 1


async def test_missing_scan_ends_with_null_status() -> None:
    assert (await collect(Feed([], [None]).stream()))[-1] == end_frame(None)


@pytest.mark.parametrize(
    ("header", "since", "expected"),
    [(None, None, 0), ("41", None, 41), (None, 7, 7), ("3", 9, 9), ("junk", 5, 5), ("-4", None, 0)],
)
def test_parse_cursor(header: str | None, since: int | None, expected: int) -> None:
    assert parse_cursor(header, since) == expected


def test_frames_are_single_line_json() -> None:
    frame = event_frame(
        EventRow(1, datetime(2026, 12, 2, tzinfo=UTC), "t", "a", {"text": "line1\nline2"})
    )
    data = [line for line in frame.splitlines() if line.startswith("data: ")]
    assert len(data) == 1 and json.loads(data[0][6:])["payload"]["text"] == "line1\nline2"


# ---- endpoint on test-db ---------------------------------------------------------------------


def parse_frames(body: str) -> list[dict[str, str]]:
    frames: list[dict[str, str]] = []
    for chunk in body.split("\n\n"):
        fields: dict[str, str] = {}
        for line in chunk.splitlines():
            if line.startswith(":"):
                fields["comment"] = line
            elif ": " in line:
                key, value = line.split(": ", 1)
                fields[key] = value
        if fields:
            frames.append(fields)
    return frames


async def _scan_with_events(db_pool: Any, n: int) -> tuple[str, str, list[int]]:
    scan_id = str(uuid.uuid4())
    slug = await create_scan(
        db_pool, scan_id=scan_id, start_url="https://example.gov/", page_budget=1
    )
    sink = PostgresEventSink(db_pool)
    for i in range(n):
        await sink(
            ScanEvent(
                scan_id=scan_id, ts=datetime.now(UTC), type="tool.finished", agent="auditor",
                payload={"i": i},
            )
        )  # fmt: skip
    rows = await db_pool.fetch(
        "select id from public.scan_events where scan_id = $1::uuid order by id", scan_id
    )
    return scan_id, slug, [r["id"] for r in rows]


def _client(db_pool: Any, **settings: Any) -> Any:
    options = {"sse_poll_s": 0.05, "sse_heartbeat_s": 0.2} | settings
    return client_for(app_with(make_resources(api_settings(**options), pool=db_pool)))


@pytest.mark.db
async def test_stream_resumes_from_last_event_id(db_pool: Any) -> None:
    scan_id, slug, ids = await _scan_with_events(db_pool, 5)
    await finish_scan(db_pool, scan_id=scan_id, status="completed")
    path = f"/api/scans/{scan_id}/events"
    async with _client(db_pool, sse_batch_size=2) as client:
        full = await client.get(path, params={"slug": slug})
        resumed = await client.get(
            path, params={"slug": slug}, headers={"Last-Event-ID": str(ids[2])}
        )
        since = await client.get(path, params={"slug": slug, "since_id": ids[3]})
        hidden = await client.get(path)
    assert full.status_code == 200
    assert full.headers["content-type"].startswith("text/event-stream")
    assert full.headers["cache-control"] == "no-cache"
    frames = parse_frames(full.text)
    assert frames[0] == {"retry": "3000"}
    assert [int(f["id"]) for f in frames if "id" in f] == ids
    assert frames[-1] == {"event": "end", "data": '{"status": "completed"}'}
    data = json.loads(frames[1]["data"])
    assert set(data) == {"id", "ts", "type", "agent", "payload"} and data["payload"] == {"i": 0}
    assert [int(f["id"]) for f in parse_frames(resumed.text) if "id" in f] == ids[3:]
    assert [int(f["id"]) for f in parse_frames(since.text) if "id" in f] == ids[4:]
    assert hidden.status_code == 404


@pytest.mark.db
async def test_stream_tails_a_running_scan(db_pool: Any) -> None:
    scan_id, slug, _ = await _scan_with_events(db_pool, 1)
    sink = PostgresEventSink(db_pool)

    async def worker() -> None:
        for i, type_ in enumerate(["verify.finished", "scan.finished"]):
            await asyncio.sleep(0.3)
            await sink(
                ScanEvent(scan_id=scan_id, ts=datetime.now(UTC), type=type_, agent="flow",
                          payload={"n": i})
            )  # fmt: skip
        await asyncio.sleep(0.3)  # the stream must stay open until the status is final
        await finish_scan(db_pool, scan_id=scan_id, status="partial")

    async with _client(db_pool) as client:
        task = asyncio.create_task(worker())
        response = await client.get(f"/api/scans/{scan_id}/events", params={"slug": slug})
        await task
    frames = parse_frames(response.text)
    types = [json.loads(f["data"])["type"] for f in frames if f.get("event") == "scan_event"]
    assert types == ["tool.finished", "verify.finished", "scan.finished"]
    assert {"comment": ": ping"} in frames  # idle gaps longer than the heartbeat
    assert frames[-1] == {"event": "end", "data": '{"status": "partial"}'}
