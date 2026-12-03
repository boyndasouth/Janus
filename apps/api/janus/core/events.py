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
    """One of EVENT_TYPES."""
    agent: str
    payload: dict[str, Any] = Field(default_factory=dict[str, Any])


EVENT_TYPES: frozenset[str] = frozenset(
    {
        "scan.started", "scan.finished", "scan.failed", "ai.unavailable", "budget.exceeded",
        "step.started", "step.finished", "tool.started", "tool.finished", "tool.failed",
        "crawl.planned", "page.not_audited", "page.detected", "cluster.created",
        "triage.selected", "fix.prepared", "remediation.stopped", "fix.needs_human",
        "fix.proposed", "verify.started", "verify.finished", "fix.retry", "audit.final",
        "report.drafted", "critic.finished", "report.revised", "report.withheld", "report.final",
        "agent.started", "agent.finished", "agent.failed", "llm.invalid_output",
        "llm.unavailable", "llm.fallback", "provider.exhausted", "persist.failed",
    }
)  # fmt: skip
"""Every event type the live UI may receive. Payloads never carry exception text: failures use
`{code, message}` from core/failures.py (tests/test_event_leaks.py checks every type)."""

STRICT = False
"""Tests set this: emitting an unregistered type raises instead of passing through."""


class UnknownEventTypeError(ValueError):
    pass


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
    if STRICT and type not in EVENT_TYPES:
        raise UnknownEventTypeError(type)
    event = ScanEvent(
        scan_id=scan_id, ts=datetime.now(UTC), type=type, agent=agent, payload=payload or {}
    )
    await _sink(event)
    return event
