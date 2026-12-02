"""emit_event: the single path for user-visible progress events (drives the live UI).

Sinks: stderr (CLI progress) and Postgres (`core/db.PostgresEventSink`, appends `scan_events`
rows that the API's SSE endpoint tails). `fanout_sink` combines them.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ScanEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    scan_id: str
    ts: datetime
    type: str
    """e.g. tool.started, tool.finished, tool.failed, agent.started, verification.result"""
    agent: str
    payload: dict[str, Any] = Field(default_factory=dict[str, Any])


EventSink = Callable[[ScanEvent], Awaitable[None]]


async def _noop_sink(event: ScanEvent) -> None:
    return None


_sink: EventSink = _noop_sink


def fanout_sink(*sinks: EventSink) -> EventSink:
    """One sink that forwards each event to every given sink, in order."""

    async def sink(event: ScanEvent) -> None:
        for target in sinks:
            await target(event)

    return sink


def set_event_sink(sink: EventSink | None) -> None:
    global _sink
    _sink = sink or _noop_sink


async def emit_event(
    scan_id: str, type: str, agent: str, payload: dict[str, Any] | None = None
) -> ScanEvent:
    event = ScanEvent(
        scan_id=scan_id, ts=datetime.now(UTC), type=type, agent=agent, payload=payload or {}
    )
    await _sink(event)
    return event
