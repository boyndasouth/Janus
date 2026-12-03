"""emit_event: the single path for user-visible progress events (drives the live UI).

Sinks: stderr (CLI progress) and Postgres (`core/db.PostgresEventSink`, appends `scan_events`
rows that the API's SSE endpoint tails). `fanout_sink` combines them.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from janus.models.events import PAYLOADS, validate_payload

log = logging.getLogger(__name__)


class ScanEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    scan_id: str
    ts: datetime
    type: str
    """One of EVENT_TYPES."""
    agent: str
    payload: dict[str, Any] = Field(default_factory=dict[str, Any])


EVENT_TYPES: frozenset[str] = frozenset(PAYLOADS)
"""Every event type the live UI may receive (payload schemas: models/events.py). Payloads never
carry exception text: failures use `{code, message}` from core/failures.py
(tests/test_event_leaks.py checks every type)."""

STRICT = False
"""Tests set this: an unregistered type or a payload that does not match its schema raises.
In production both are logged and the event is still written."""


class UnknownEventTypeError(ValueError):
    pass


def check_event(type: str, payload: dict[str, Any]) -> None:
    """Raise (STRICT) or log when `type` is unregistered or `payload` misses its schema."""
    if type not in EVENT_TYPES:
        if STRICT:
            raise UnknownEventTypeError(type)
        log.warning("unregistered event type %s", type)
        return
    try:
        validate_payload(type, payload)
    except ValueError as exc:  # pydantic.ValidationError
        if STRICT:
            raise
        log.warning("event %s payload does not match its schema: %s", type, exc)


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
    check_event(type, payload or {})
    event = ScanEvent(
        scan_id=scan_id, ts=datetime.now(UTC), type=type, agent=agent, payload=payload or {}
    )
    await _sink(event)
    return event
