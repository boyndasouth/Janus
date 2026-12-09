"""arq worker (janus/worker.py): the full job on fixture 01 from recorded LLM responses, and the
lifecycle edges: duplicate delivery, worker restart, cancellation, stale heartbeats, orphaned
queued scans. Needs test-db + Redis (+ Chromium for the full job)."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest
from arq import Worker
from arq.jobs import Job, JobStatus

from janus import scan_runner
from janus.core.config import Settings
from janus.core.db import create_scan
from janus.core.queue import JOB_NAME
from janus.scan_runner import STOPPED_MESSAGE
from janus.worker import (
    RESTARTED_MESSAGE,
    STALE_MESSAGE,
    WorkerState,
    fail_stale_scans,
    purge_evidence,
    reconcile,
    requeue_orphans,
    revisit_pages,
    run_scan_job,
    worker_options,
)
from tests.conftest import TEST_DATABASE_URL
from tests.leaks import LEAK_PATTERNS

pytestmark = [pytest.mark.db, pytest.mark.redis]


def _settings(tool_settings: Settings, **over: Any) -> Settings:
    return tool_settings.model_copy(
        update={"database_url": TEST_DATABASE_URL, "worker_heartbeat_s": 30.0} | over
    )


async def _row(pool: Any, scan_id: str) -> dict[str, Any]:
    return dict(
        await pool.fetchrow(
            "select status, error, started_at, finished_at, score_before, score_after"
            " from public.scans where id = $1::uuid",
            scan_id,
        )
    )


async def _events(pool: Any, scan_id: str) -> list[tuple[int, str]]:
    rows = await pool.fetch(
        "select id, type from public.scan_events where scan_id = $1::uuid order by id", scan_id
    )
    return [(r["id"], r["type"]) for r in rows]


def _ctx(settings: Settings, pool: Any, redis: Any, job_try: int = 1) -> dict[str, Any]:
    state = WorkerState(settings=settings, pool=pool, http=httpx.AsyncClient(), storage=None)
    return {"janus": state, "redis": redis, "job_try": job_try}


def test_worker_options_never_retry_and_fit_the_budget(tool_settings: Settings) -> None:
    options = worker_options(tool_settings.model_copy(update={"max_scan_seconds": 300.0}))
    assert options["job_timeout"] == 300.0 + tool_settings.job_timeout_grace_s
    assert options["max_jobs"] == 1 and options["retry_jobs"] is False
    [function] = options["functions"]
    assert function.name == JOB_NAME and function.max_tries == 2


@pytest.mark.browser
async def test_worker_runs_a_queued_scan_end_to_end(
    db_pool: Any, redis_client: Any, tool_settings: Settings, fixture_base_url: str
) -> None:
    settings = _settings(
        tool_settings,
        llm_primary_model="gemini/recorded",
        llm_cassette_mode="replay",
        llm_cassette_dir=Settings(_env_file=None).llm_cassette_dir,  # pyright: ignore[reportCallIssue]
        arq_poll_delay_s=0.1,
    )
    if not any(settings.llm_cassette_dir.glob("*/*.json")):
        pytest.skip("no recorded cassettes")
    scan_id = str(uuid.uuid4())
    url = f"{fixture_base_url}/01-form-labels.html"
    # test-db is shared and long-lived: settle other tests' queued/running rows, or the startup
    # reconciler (correctly) re-queues and runs them too.
    await db_pool.execute(
        "update public.scans set status = 'failed', error = 'test cleanup', finished_at = now()"
        " where status in ('queued', 'running')"
    )
    await create_scan(db_pool, scan_id=scan_id, start_url=url, page_budget=1, status="queued")
    await redis_client.enqueue_job(JOB_NAME, scan_id, _job_id=scan_id)

    options: dict[str, Any] = worker_options(settings) | {"cron_jobs": None}
    worker = Worker(
        **options,
        redis_pool=redis_client,
        burst=True,
        handle_signals=False,
    )
    await worker.main()
    await options["on_shutdown"](worker.ctx)  # not worker.close(): the fixture owns the redis pool

    assert worker.jobs_complete == 1 and worker.jobs_failed == 0
    row = await _row(db_pool, scan_id)
    assert row["status"] == "completed" and row["error"] is None
    assert row["started_at"] is not None and row["finished_at"] is not None
    assert row["score_before"] is not None and row["score_after"] is not None
    counts = await db_pool.fetchrow(
        """
        select (select count(*) from public.issue_clusters where scan_id = $1::uuid) as clusters,
               (select count(*) from public.verifications v
                  join public.fix_proposals p on p.id = v.proposal_id
                  join public.issue_clusters c on c.id = p.cluster_id
                 where c.scan_id = $1::uuid and v.status = 'verified') as verified,
               (select count(*) from public.reports where scan_id = $1::uuid) as reports
        """,
        scan_id,
    )
    assert counts["clusters"] > 0 and counts["verified"] >= 1 and counts["reports"] == 1
    events = await _events(db_pool, scan_id)
    types = [t for _, t in events]
    assert types[0] == "scan.started" and types[-1] == "scan.finished"
    assert "persist.failed" not in types and "verify.finished" in types
    ids = [i for i, _ in events]
    assert ids == sorted(ids)
    assert await Job(scan_id, redis_client).status() == JobStatus.complete


async def test_duplicate_delivery_is_skipped(
    db_pool: Any, redis_client: Any, tool_settings: Settings
) -> None:
    scan_id = str(uuid.uuid4())
    await create_scan(db_pool, scan_id=scan_id, start_url="https://example.gov/", page_budget=1)
    result = await run_scan_job(_ctx(_settings(tool_settings), db_pool, redis_client), scan_id)
    assert result == "skipped"  # already running elsewhere: not claimed again
    assert (await _row(db_pool, scan_id))["status"] == "running"


async def test_second_try_after_a_crash_fails_the_scan_once(
    db_pool: Any, redis_client: Any, tool_settings: Settings
) -> None:
    from janus.core.db import PostgresEventSink
    from janus.core.events import set_event_sink

    scan_id = str(uuid.uuid4())
    await create_scan(db_pool, scan_id=scan_id, start_url="https://example.gov/", page_budget=1)
    ctx = _ctx(_settings(tool_settings), db_pool, redis_client, job_try=2)
    set_event_sink(PostgresEventSink(db_pool))
    try:
        assert await run_scan_job(ctx, scan_id) == "failed"
        assert await run_scan_job(ctx, scan_id) == "failed"
    finally:
        set_event_sink(None)
    row = await _row(db_pool, scan_id)
    assert row["status"] == "failed" and row["error"] == RESTARTED_MESSAGE
    assert [t for _, t in await _events(db_pool, scan_id)] == ["scan.failed"]


async def test_cancelled_job_leaves_a_failed_row(
    db_pool: Any, redis_client: Any, tool_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = asyncio.Event()

    async def hang(*args: Any, **kwargs: Any) -> Any:
        started.set()
        await asyncio.sleep(3600)

    monkeypatch.setattr(scan_runner, "run_scan", hang)
    scan_id = str(uuid.uuid4())
    await create_scan(
        db_pool, scan_id=scan_id, start_url="https://example.gov/", page_budget=1, status="queued"
    )
    task = asyncio.create_task(
        run_scan_job(_ctx(_settings(tool_settings), db_pool, redis_client), scan_id)
    )
    await asyncio.wait_for(started.wait(), 10)
    assert (await _row(db_pool, scan_id))["status"] == "running"
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    row = await _row(db_pool, scan_id)
    assert row["status"] == "failed" and row["error"] == STOPPED_MESSAGE


async def test_scan_errors_are_recorded_without_internals(
    db_pool: Any, redis_client: Any, tool_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def explode(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("password=hunter2 at /app/janus/x.py")

    monkeypatch.setattr(scan_runner, "run_scan", explode)
    scan_id = str(uuid.uuid4())
    await create_scan(
        db_pool, scan_id=scan_id, start_url="https://example.gov/", page_budget=1, status="queued"
    )
    ctx = _ctx(_settings(tool_settings), db_pool, redis_client)
    assert await run_scan_job(ctx, scan_id) == "failed"
    row = await _row(db_pool, scan_id)
    assert row["status"] == "failed"
    assert row["error"] == "The scan failed unexpectedly."


async def test_rejected_url_is_explained(
    db_pool: Any, redis_client: Any, tool_settings: Settings
) -> None:
    scan_id = str(uuid.uuid4())
    await create_scan(
        db_pool, scan_id=scan_id, start_url="http://127.0.0.2:8080/", page_budget=1,
        status="queued",
    )  # fmt: skip
    ctx = _ctx(_settings(tool_settings), db_pool, redis_client)
    assert await run_scan_job(ctx, scan_id) == "failed"
    row = await _row(db_pool, scan_id)
    assert row["status"] == "failed" and row["error"].startswith("The URL cannot be scanned:")


@pytest.mark.parametrize("where", ["flow", "url"])
async def test_failed_scan_events_carry_a_code_and_plain_message(
    db_pool: Any,
    redis_client: Any,
    tool_settings: Settings,
    fixture_base_url: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    where: str,
) -> None:
    """A failing scan's SSE stream has no traceback, file path or exception class name; the
    full exception goes to the server log only."""
    import json
    import re

    from janus.core.db import PostgresEventSink
    from janus.core.events import set_event_sink
    from janus.flows import run as run_module
    from tests.api_support import api_settings, app_with, client_for, make_resources
    from tests.test_sse import parse_frames

    def broken_browser(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError(
            "Traceback (most recent call last):\n"
            '  File "/app/janus/tools/browser.py", line 9\n'
            "ValueError: password=hunter2"
        )

    monkeypatch.setattr(run_module, "launch_browser", broken_browser)
    url = f"{fixture_base_url}/01-form-labels.html" if where == "flow" else "http://127.0.0.2/"
    scan_id = str(uuid.uuid4())
    slug = await create_scan(
        db_pool, scan_id=scan_id, start_url=url, page_budget=1, status="queued"
    )
    settings = _settings(tool_settings, llm_primary_model="")
    set_event_sink(PostgresEventSink(db_pool))
    try:
        assert await run_scan_job(_ctx(settings, db_pool, redis_client), scan_id) == "failed"
    finally:
        set_event_sink(None)

    app = app_with(make_resources(api_settings(sse_poll_s=0.05), pool=db_pool))
    async with client_for(app) as client:
        response = await client.get(f"/api/scans/{scan_id}/events", params={"slug": slug})
    frames = parse_frames(response.text)
    events = [json.loads(f["data"]) for f in frames if f.get("event") == "scan_event"]
    [failed] = [e for e in events if e["type"] == "scan.failed"]
    row = await _row(db_pool, scan_id)
    if where == "flow":
        assert failed["payload"] == {"code": "internal", "message": row["error"]}
        assert "hunter2" in caplog.text  # the full exception is in the server log
    else:
        assert failed["payload"]["code"] == "url_rejected"
        assert failed["payload"]["message"] == row["error"]
    assert frames[-1] == {"event": "end", "data": '{"status": "failed"}'}
    for pattern in LEAK_PATTERNS:
        assert not re.search(pattern, response.text), pattern


async def test_reconcile_fails_stale_scans_and_requeues_orphans(
    db_pool: Any, redis_client: Any, tool_settings: Settings
) -> None:
    stale, live, orphan = (str(uuid.uuid4()) for _ in range(3))
    for scan_id in (stale, live):
        await create_scan(db_pool, scan_id=scan_id, start_url="https://example.gov/", page_budget=1)
    await db_pool.execute(
        "update public.scans set heartbeat_at = now() - interval '10 minutes' where id = $1::uuid",
        stale,
    )
    await db_pool.execute("update public.scans set heartbeat_at = now() where id = $1::uuid", live)
    await create_scan(
        db_pool, scan_id=orphan, start_url="https://example.gov/", page_budget=1, status="queued"
    )
    ctx = _ctx(_settings(tool_settings), db_pool, redis_client)
    await reconcile(ctx)
    assert (await _row(db_pool, stale))["status"] == "failed"
    assert (await _row(db_pool, stale))["error"] == STALE_MESSAGE
    assert (await _row(db_pool, live))["status"] == "running"
    assert await Job(orphan, redis_client).status() == JobStatus.queued
    # Running it again changes nothing: the job exists, the stale scan is already failed.
    assert orphan not in await requeue_orphans(db_pool, redis_client)
    assert stale not in await fail_stale_scans(db_pool, stale_after_s=90)


async def test_revisit_pages_are_the_audited_pages_of_the_earlier_scan(db_pool: Any) -> None:
    earlier = str(uuid.uuid4())
    await create_scan(db_pool, scan_id=earlier, start_url="https://example.gov/", page_budget=3)
    for index, url, status in [
        (1, "https://example.gov/b", "audited"),
        (0, "https://example.gov/", "audited"),
        (2, "https://example.gov/c", "not_audited"),
    ]:
        await db_pool.execute(
            "insert into public.pages (scan_id, page_index, url, status)"
            " values ($1::uuid, $2, $3, $4)",
            earlier, index, url, status,
        )  # fmt: skip
    assert await revisit_pages(db_pool, earlier) == [
        "https://example.gov/",
        "https://example.gov/b",
    ]
    assert await revisit_pages(db_pool, None) == []


async def test_purge_without_storage_is_a_no_op(
    db_pool: Any, redis_client: Any, tool_settings: Settings
) -> None:
    assert await purge_evidence(_ctx(_settings(tool_settings), db_pool, redis_client)) == 0


@pytest.mark.browser
async def test_rescan_of_an_unchanged_page_finds_the_same_checked_findings(
    db_pool: Any, redis_client: Any, tool_settings: Settings, fixture_base_url: str
) -> None:
    """Fixture 01 scanned, then re-scanned (replayed LLM): the same page, the crawl plan reused,
    and every deterministic finding still detected; nothing new, nothing gone."""
    from janus.compare import FindingRow, PageRow, compare_scans
    from janus.core import repo

    settings = _settings(
        tool_settings,
        llm_primary_model="gemini/recorded",
        llm_cassette_mode="replay",
        llm_cassette_dir=Settings(_env_file=None).llm_cassette_dir,  # pyright: ignore[reportCallIssue]
    )
    if not any(settings.llm_cassette_dir.glob("*/*.json")):
        pytest.skip("no recorded cassettes")
    url = f"{fixture_base_url}/01-form-labels.html"
    first, again = str(uuid.uuid4()), str(uuid.uuid4())
    ctx = _ctx(settings, db_pool, redis_client)
    await create_scan(db_pool, scan_id=first, start_url=url, page_budget=1, status="queued")
    assert await run_scan_job(ctx, first) == "completed"
    await create_scan(
        db_pool, scan_id=again, start_url=url, page_budget=1, status="queued", rescan_of=first
    )
    assert await run_scan_job(ctx, again) == "completed"

    async def load(scan_id: str) -> tuple[list[PageRow], list[FindingRow]]:
        pages = [PageRow(p["url"], p["status"]) for p in await repo.scan_pages(db_pool, scan_id)]
        findings = [
            FindingRow(
                evidence_id=f["evidence_id"], page_url=f["page_url"], source=f["source"],
                kind=f["kind"], confidence=f["confidence"], wcag_sc=list(f["wcag_sc"]),
                impact=f["impact"], selectors=list(f["selectors"]), instances=f["instances"],
            )
            for f in await repo.scan_findings(db_pool, scan_id)
        ]  # fmt: skip
        return pages, findings

    pages_a, findings_a = await load(first)
    pages_b, findings_b = await load(again)
    result = compare_scans(pages_a, pages_b, findings_a, findings_b)
    counts = result.checked.counts
    assert result.pages_compared == [p.url for p in pages_a] and not result.pages_not_compared
    assert counts.still_detected > 0
    assert (counts.no_longer_detected, counts.new) == (0, 0)
