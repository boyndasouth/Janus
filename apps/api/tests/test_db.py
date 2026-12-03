"""Postgres scans rows + scan_events sink against the real migrations (compose `test-db`).

Skipped unless TEST_DATABASE_URL is set:
    docker compose --profile db up -d test-db
    docker compose run --rm -e TEST_DATABASE_URL=postgresql://postgres@test-db:5432/postgres \
        api uv run pytest -m db
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator
from typing import Any, cast

import asyncpg  # pyright: ignore[reportMissingTypeStubs]
import pytest
import pytest_asyncio

from janus.cli import scan_command
from janus.core.config import Settings
from janus.core.db import PostgresEventSink, create_pool, create_scan, finish_scan
from janus.core.events import emit_event, set_event_sink

DSN = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = [
    pytest.mark.db,
    pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL not set (compose test-db)"),
]


@pytest.fixture
def db_settings(tool_settings: Settings) -> Settings:
    return tool_settings.model_copy(update={"database_url": DSN})


@pytest_asyncio.fixture(loop_scope="session")
async def pool(db_settings: Settings) -> AsyncIterator[asyncpg.Pool]:
    p = await create_pool(db_settings)
    try:
        yield p
    finally:
        await p.close()


async def _rows(pool: asyncpg.Pool, sql: str, *args: Any) -> list[dict[str, Any]]:
    records = cast(list[Any], await pool.fetch(sql, *args))  # pyright: ignore[reportUnknownMemberType]
    return [dict(r) for r in records]


async def test_scan_row_and_events_roundtrip(pool: asyncpg.Pool) -> None:
    scan_id = str(uuid.uuid4())
    slug = await create_scan(pool, scan_id=scan_id, start_url="https://a.gov/", page_budget=2)
    sink = PostgresEventSink(pool)
    set_event_sink(sink)
    try:
        await emit_event(scan_id, "scan.started", "flow", STARTED)
        await emit_event(scan_id, "audit.final", "verifier", AUDIT)
    finally:
        set_event_sink(None)
    await finish_scan(
        pool, scan_id=scan_id, status="partial", tokens_used=1234, cost_estimate_usd=0.01234
    )

    [scan] = await _rows(pool, "select * from public.scans where id = $1::uuid", scan_id)
    assert scan["status"] == "partial" and scan["tokens_used"] == 1234
    assert float(scan["cost_estimate_usd"]) == pytest.approx(0.0123)
    assert scan["share_slug"] == slug and scan["finished_at"] is not None
    events = await _rows(
        pool,
        "select type, agent, payload from public.scan_events where scan_id = $1::uuid order by id",
        scan_id,
    )
    assert [(e["type"], e["agent"]) for e in events] == [
        ("scan.started", "flow"),
        ("audit.final", "verifier"),
    ]
    assert json.loads(events[1]["payload"]) == AUDIT  # nested JSON round-trips
    assert sink.failures == 0


STARTED = {"url": "https://a.gov/", "page_budget": 1, "ai": False}
AUDIT = {
    "pages": [0],
    "score_before": 50,
    "score_after": 80,
    "downgraded": [],
    "errors": [{"page": 1, "code": "page_timeout", "message": "The page took too long."}],
}


async def test_sink_failure_is_not_fatal(pool: asyncpg.Pool) -> None:
    sink = PostgresEventSink(pool)
    set_event_sink(sink)
    try:
        # no scans row: the foreign key rejects the insert
        await emit_event(str(uuid.uuid4()), "scan.started", "flow", STARTED)
    finally:
        set_event_sink(None)
    assert sink.failures == 1


async def test_share_slugs_are_unique(pool: asyncpg.Pool) -> None:
    slugs = {
        await create_scan(
            pool, scan_id=str(uuid.uuid4()), start_url="https://a.gov/", page_budget=1
        )
        for _ in range(5)
    }
    assert len(slugs) == 5


@pytest.mark.browser
async def test_cli_scan_command_persists_events(
    pool: asyncpg.Pool, db_settings: Settings, fixture_base_url: str
) -> None:
    scan_id = str(uuid.uuid4())
    state = await scan_command(
        f"{fixture_base_url}/03-focus-trap-modal.html",
        settings=db_settings,
        page_budget=1,
        scan_id=scan_id,
        use_llm=False,
        progress=None,
    )
    assert state.clusters
    [scan] = await _rows(
        pool, "select status, page_budget from public.scans where id = $1::uuid", scan_id
    )
    assert scan == {"status": "completed", "page_budget": 1}
    types = [
        e["type"]
        for e in await _rows(
            pool,
            "select type from public.scan_events where scan_id = $1::uuid order by id",
            scan_id,
        )
    ]
    assert types[0] == "scan.started" and types[-1] == "scan.finished"
    assert {"ai.unavailable", "step.started", "tool.finished", "triage.selected"} <= set(types)
    assert "persist.failed" not in types
    # Results are persisted during the scan (Milestone 4), not only the events.
    [counts] = await _rows(
        pool,
        """
        select (select count(*) from public.pages where scan_id = $1::uuid) as pages,
               (select count(*) from public.issue_clusters where scan_id = $1::uuid) as clusters,
               (select count(*) from public.reports where scan_id = $1::uuid) as reports,
               (select score_before from public.scans where id = $1::uuid) as score_before
        """,
        scan_id,
    )
    assert counts["pages"] == 1 and counts["clusters"] == len(state.clusters)
    assert counts["reports"] == 1 and counts["score_before"] == state.score_before


async def test_create_scan_sets_cache_key_and_start_time(pool: asyncpg.Pool) -> None:
    running, queued = str(uuid.uuid4()), str(uuid.uuid4())
    await create_scan(pool, scan_id=running, start_url="https://a.gov/x", page_budget=2)
    await create_scan(
        pool,
        scan_id=queued,
        start_url="https://A.gov:443/x",
        normalized_url="https://a.gov/x",
        page_budget=5,
        status="queued",
    )
    rows = {
        str(r["id"]): r
        for r in await _rows(
            pool,
            "select id, normalized_url, started_at from public.scans where id = any($1::uuid[])",
            [running, queued],
        )
    }
    assert rows[running]["normalized_url"] == "https://a.gov/x"  # defaults to start_url
    assert rows[running]["started_at"] is not None
    assert rows[queued]["normalized_url"] == "https://a.gov/x"
    assert rows[queued]["started_at"] is None  # set by the worker when the job starts


async def test_example_scans_are_marked(pool: asyncpg.Pool) -> None:
    plain, example = str(uuid.uuid4()), str(uuid.uuid4())
    await create_scan(pool, scan_id=plain, start_url="https://a.gov/", page_budget=1)
    await create_scan(
        pool, scan_id=example, start_url="https://a.gov/", page_budget=1, is_example=True
    )
    rows = await _rows(
        pool,
        "select id::text, is_example from public.scans where id = any($1::uuid[])",
        [plain, example],
    )
    assert {r["id"]: r["is_example"] for r in rows} == {plain: False, example: True}
