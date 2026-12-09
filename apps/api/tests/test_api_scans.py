"""Scan routes (SPEC §8) against the real migrations (test-db) and Redis: creation, SSRF at the
boundary, page budgets, the 24 h cache, rate limits, queue position, access by owner or share
slug, issues/report/share/examples/queue/me. DNS is a fake resolver; no network."""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from arq.jobs import Job, JobStatus

from janus.agents.report import deterministic_report
from janus.core import repo
from janus.core.persist import PostgresRecorder
from janus.routes.deps import Resources
from tests.api_support import (
    USER_A,
    USER_B,
    Keys,
    api_settings,
    app_with,
    client_for,
    es256_token,
    make_resources,
)
from tests.test_persist import _with_evidence  # pyright: ignore[reportPrivateUsage]
from tests.test_report import label_id, scan_state

pytestmark = [pytest.mark.db, pytest.mark.redis]


async def fake_resolver(host: str, port: int) -> list[str]:
    if host.endswith(".internal.test"):
        return ["10.0.0.7"]
    return ["93.184.215.14"]


def new_url() -> str:
    return f"https://site-{uuid.uuid4().hex[:10]}.example.gov/"


def new_ip() -> str:
    n = uuid.uuid4().int
    return f"203.0.{n % 250}.{(n >> 8) % 250 + 1}"


class FakeStorage:
    async def sign(self, object_paths: list[str], ttl_s: int) -> dict[str, str | None]:
        return {p: f"https://signed.test/{p}?ttl={ttl_s}" for p in object_paths}


@asynccontextmanager
async def api(
    db_pool: Any, redis_client: Any, keys: Keys | None = None, **settings: Any
) -> AsyncGenerator[tuple[httpx.AsyncClient, Resources]]:
    # test-db outlives a test run, so queued rows pile up: only the queue-full test lowers this.
    settings = {"max_queue_depth": 1_000_000} | settings
    resources = make_resources(
        api_settings(trusted_proxy_hops=1, **settings),
        keys=keys,
        pool=db_pool,
        redis=redis_client,
        resolver=fake_resolver,
        storage=FakeStorage(),
    )
    async with client_for(app_with(resources)) as client:
        yield client, resources


def anon(ip: str) -> dict[str, str]:
    return {"X-Forwarded-For": ip}


def bearer(keys: Keys, sub: str = USER_A) -> dict[str, str]:
    return {"Authorization": f"Bearer {es256_token(keys, sub=sub)}"}


async def _ensure_users(db_pool: Any) -> None:
    await db_pool.execute(
        "insert into auth.users (id) values ($1::uuid), ($2::uuid) on conflict do nothing",
        USER_A,
        USER_B,
    )


# ---- creation ------------------------------------------------------------------------------


async def test_create_scan_queues_a_job(db_pool: Any, redis_client: Any) -> None:
    async with api(db_pool, redis_client) as (client, _):
        url = new_url()
        response = await client.post("/api/scans", json={"url": url}, headers=anon(new_ip()))
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "queued" and body["cached"] is False
    assert body["page_budget"] == 5  # anonymous budget
    assert body["queue_position"] >= 1 and body["estimated_start_seconds"] >= 0
    assert len(body["share_slug"]) >= 12
    job = Job(body["scan_id"], redis_client)
    assert await job.status() == JobStatus.queued
    row = await repo.get_scan(db_pool, body["scan_id"])
    assert row is not None and row["normalized_url"] == url and row["user_id"] is None


async def test_url_is_normalized_and_cached_for_24h(db_pool: Any, redis_client: Any) -> None:
    host = f"site-{uuid.uuid4().hex[:8]}.example.gov"
    ip = new_ip()
    async with api(db_pool, redis_client, rate_limit_anon_per_hour=1) as (client, _):
        first = await client.post(
            "/api/scans", json={"url": f"HTTPS://{host.upper()}:443/a#top"}, headers=anon(ip)
        )
        again = await client.post("/api/scans", json={"url": f"https://{host}/a"}, headers=anon(ip))
    assert first.status_code == 201 and again.status_code == 200
    assert again.json()["cached"] is True
    assert again.json()["scan_id"] == first.json()["scan_id"]  # no rate-limit cost (limit 1)
    row = await repo.get_scan(db_pool, first.json()["scan_id"])
    assert row is not None and row["start_url"] == f"https://{host}/a"


async def test_fourth_anonymous_scan_in_an_hour_is_rate_limited(
    db_pool: Any, redis_client: Any
) -> None:
    ip = new_ip()
    async with api(db_pool, redis_client) as (client, _):
        codes = [
            (await client.post("/api/scans", json={"url": new_url()}, headers=anon(ip)))
            for _ in range(4)
        ]
        other_ip = await client.post("/api/scans", json={"url": new_url()}, headers=anon(new_ip()))
    assert [r.status_code for r in codes] == [201, 201, 201, 429]
    limited = codes[3]
    assert limited.json()["error"]["code"] == "rate_limited"
    assert 3500 <= int(limited.headers["Retry-After"]) <= 3600
    assert other_ip.status_code == 201


async def test_signed_in_users_get_their_own_limit_and_budget(
    db_pool: Any, redis_client: Any
) -> None:
    await _ensure_users(db_pool)
    keys = Keys()
    sub = str(uuid.uuid4())
    await db_pool.execute("insert into auth.users (id) values ($1::uuid)", sub)
    async with api(db_pool, redis_client, keys, rate_limit_user_per_hour=2) as (client, _):
        headers = bearer(keys, sub) | anon(new_ip())
        big = await client.post("/api/scans", json={"url": new_url(), "pages": 50}, headers=headers)
        second = await client.post("/api/scans", json={"url": new_url()}, headers=headers)
        third = await client.post("/api/scans", json={"url": new_url()}, headers=headers)
        too_many = await client.post(
            "/api/scans", json={"url": new_url(), "pages": 51}, headers=headers
        )
    assert big.status_code == 201 and big.json()["page_budget"] == 15
    assert second.status_code == 201
    assert third.status_code == 429 and "per account" in third.json()["error"]["message"]
    assert too_many.status_code == 422 and too_many.json()["error"]["code"] == "validation_error"
    row = await repo.get_scan(db_pool, big.json()["scan_id"])
    assert row is not None and row["user_id"] == sub


async def test_anonymous_page_request_is_capped(db_pool: Any, redis_client: Any) -> None:
    async with api(db_pool, redis_client) as (client, _):
        r = await client.post(
            "/api/scans", json={"url": new_url(), "pages": 12}, headers=anon(new_ip())
        )
        two = await client.post(
            "/api/scans", json={"url": new_url(), "pages": 2}, headers=anon(new_ip())
        )
    assert r.json()["page_budget"] == 5 and two.json()["page_budget"] == 2


async def test_cache_never_hands_out_another_users_scan(db_pool: Any, redis_client: Any) -> None:
    await _ensure_users(db_pool)
    keys = Keys()
    owned_url, anon_url = new_url(), new_url()
    async with api(db_pool, redis_client, keys) as (client, _):
        a = await client.post("/api/scans", json={"url": owned_url}, headers=bearer(keys))
        b = await client.post("/api/scans", json={"url": owned_url}, headers=bearer(keys, USER_B))
        anon_same = await client.post("/api/scans", json={"url": owned_url}, headers=anon(new_ip()))
        a_again = await client.post("/api/scans", json={"url": owned_url}, headers=bearer(keys))
        public = await client.post("/api/scans", json={"url": anon_url}, headers=anon(new_ip()))
        a_public = await client.post("/api/scans", json={"url": anon_url}, headers=bearer(keys))
    assert a.status_code == b.status_code == anon_same.status_code == 201
    assert len({a.json()["scan_id"], b.json()["scan_id"], anon_same.json()["scan_id"]}) == 3
    assert a_again.json() | {
        "queue_position": None,
        "estimated_start_seconds": None,
    } == a.json() | {
        "cached": True,
        "queue_position": None,
        "estimated_start_seconds": None,
    }
    # An anonymous scan is reused for a signed-in user only if it covers their page request.
    assert a_public.status_code == 201  # anon scan covered 5 pages, the user asked for 15
    async with api(db_pool, redis_client, keys) as (client, _):
        small = await client.post(
            "/api/scans", json={"url": anon_url, "pages": 5}, headers=bearer(keys, USER_B)
        )
    assert small.json()["cached"] is True and small.json()["scan_id"] == public.json()["scan_id"]


# ---- refusals ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "code"),
    [
        ("https://db.internal.test/", "blocked_ip"),
        ("ftp://example.gov/", "scheme_not_allowed"),
        ("https://user:pw@example.gov/", "credentials_not_allowed"),
        ("https://example.gov:8443/", "port_not_allowed"),
    ],
)
async def test_unsafe_urls_are_rejected_at_the_boundary(
    db_pool: Any, redis_client: Any, url: str, code: str
) -> None:
    ip = new_ip()
    async with api(db_pool, redis_client, rate_limit_anon_per_hour=1) as (client, _):
        response = await client.post("/api/scans", json={"url": url}, headers=anon(ip))
        ok = await client.post("/api/scans", json={"url": new_url()}, headers=anon(ip))
    assert response.status_code == 422 and response.json()["error"]["code"] == code
    assert ok.status_code == 201  # a rejected URL does not use up the hourly limit


async def test_body_validation_uses_error_shape(db_pool: Any, redis_client: Any) -> None:
    async with api(db_pool, redis_client) as (client, _):
        response = await client.post("/api/scans", json={"pages": 2})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert "url" in response.json()["error"]["message"]


async def test_queue_full_refunds_the_rate_limit(db_pool: Any, redis_client: Any) -> None:
    ip = new_ip()
    async with api(db_pool, redis_client, max_queue_depth=0, rate_limit_anon_per_hour=1) as (
        client,
        _,
    ):
        full = await client.post("/api/scans", json={"url": new_url()}, headers=anon(ip))
    assert full.status_code == 503 and full.json()["error"]["code"] == "queue_full"
    async with api(db_pool, redis_client, rate_limit_anon_per_hour=1) as (client, _):
        ok = await client.post("/api/scans", json={"url": new_url()}, headers=anon(ip))
    assert ok.status_code == 201


async def test_no_redis_means_no_new_scans(db_pool: Any, redis_client: Any) -> None:
    async with api(db_pool, redis_client) as (client, resources):
        resources.redis = None
        response = await client.post("/api/scans", json={"url": new_url()})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "queue_unavailable"


class _BrokenQueue:
    def __init__(self, redis: Any) -> None:
        self._redis = redis

    def __getattr__(self, name: str) -> Any:
        return getattr(self._redis, name)

    async def enqueue_job(self, *args: Any, **kwargs: Any) -> None:
        raise ConnectionError("redis went away")


async def test_enqueue_failure_marks_the_scan_failed(db_pool: Any, redis_client: Any) -> None:
    url = new_url()
    async with api(db_pool, redis_client) as (client, resources):
        resources.redis = _BrokenQueue(redis_client)
        response = await client.post("/api/scans", json={"url": url}, headers=anon(new_ip()))
    assert response.status_code == 503
    row = await db_pool.fetchrow(
        "select status, error from public.scans where normalized_url = $1", url
    )
    assert row["status"] == "failed" and row["error"] == "The scan could not be queued."


# ---- reads ---------------------------------------------------------------------------------


async def _created(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, Any]:
    response = await client.post("/api/scans", json={"url": new_url()}, headers=headers)
    assert response.status_code == 201
    return response.json()


async def test_scan_is_readable_by_owner_or_slug_only(db_pool: Any, redis_client: Any) -> None:
    await _ensure_users(db_pool)
    keys = Keys()
    async with api(db_pool, redis_client, keys) as (client, _):
        mine = await _created(client, bearer(keys) | anon(new_ip()))
        path = f"/api/scans/{mine['scan_id']}"
        results = {
            "none": await client.get(path),
            "slug_query": await client.get(path, params={"slug": mine["share_slug"]}),
            "slug_header": await client.get(path, headers={"X-Share-Slug": mine["share_slug"]}),
            "wrong_slug": await client.get(path, params={"slug": "x" * 12}),
            "owner": await client.get(path, headers=bearer(keys)),
            "other_user": await client.get(path, headers=bearer(keys, USER_B)),
            "missing": await client.get(f"/api/scans/{uuid.uuid4()}", params={"slug": "x"}),
            "malformed": await client.get("/api/scans/not-a-uuid"),
        }
    codes = {k: r.status_code for k, r in results.items()}
    assert codes == {
        "none": 404, "slug_query": 200, "slug_header": 200, "wrong_slug": 404,
        "owner": 200, "other_user": 404, "missing": 404, "malformed": 422,
    }  # fmt: skip
    assert results["none"].json() == results["missing"].json()  # existence never leaks
    summary = results["owner"].json()
    assert summary["status"] == "queued" and summary["queue_position"] >= 1
    assert summary["start_url"].startswith("https://site-")


async def test_issues_report_and_share_link(
    db_pool: Any, redis_client: Any, tmp_path: Path
) -> None:
    async with api(db_pool, redis_client) as (client, _):
        created = await _created(client, anon(new_ip()))
        scan_id, slug = created["scan_id"], created["share_slug"]
        q = {"slug": slug}
        not_ready = await client.get(f"/api/scans/{scan_id}/report", params=q)
        shot = tmp_path / "c-before.png"
        shot.write_bytes(b"png")
        state = _with_evidence(scan_state(scan_id=scan_id), [shot])
        state = state.model_copy(update={"report": deterministic_report(state), "critic_passes": 1})
        await PostgresRecorder(db_pool).sync(state, "final")
        issues = await client.get(f"/api/scans/{scan_id}/issues", params=q)
        report = await client.get(f"/api/scans/{scan_id}/report", params=q)
        hidden = await client.get(f"/api/scans/{scan_id}/issues")
        shared = await client.get(f"/api/r/{slug}")
        unknown = await client.get("/api/r/nope")
    assert not_ready.status_code == 404
    assert not_ready.json()["error"]["code"] == "report_not_ready"
    assert hidden.status_code == 404
    clusters = issues.json()["clusters"]
    assert {c["id"] for c in clusters} == {c.id for c in state.clusters}
    fixed = next(c for c in clusters if c["id"] == label_id(state))
    assert fixed["status"] == "fixed_verified" and fixed["wcag_sc"] == ["4.1.2"]
    [proposal] = fixed["proposals"]
    assert proposal["attempt"] == 2 and proposal["edits"][0]["selector"] == "#email"
    verification = proposal["verification"]
    assert verification["status"] == "verified" and verification["violations_after"] == 0
    assert verification["evidence_urls"] == [f"https://signed.test/{scan_id}/c-before.png?ttl=3600"]
    body = report.json()
    assert report.status_code == 200 and body["critic_passes"] == 1
    assert body["report"]["score_before"] == 54 and body["report"]["disclaimer"]
    assert shared.status_code == 200 and shared.json()["id"] == scan_id
    assert unknown.status_code == 404


async def test_queue_examples_and_history(db_pool: Any, redis_client: Any) -> None:
    await _ensure_users(db_pool)
    keys = Keys()
    sub = str(uuid.uuid4())
    await db_pool.execute("insert into auth.users (id) values ($1::uuid)", sub)
    async with api(db_pool, redis_client, keys) as (client, _):
        made = [await _created(client, bearer(keys, sub) | anon(new_ip())) for _ in range(3)]
        await db_pool.execute(
            "update public.scans set is_example = true, status = 'completed' where id = $1::uuid",
            made[0]["scan_id"],
        )
        queue = await client.get("/api/queue")
        examples = await client.get("/api/examples")
        page1 = await client.get("/api/me/scans", params={"limit": 2}, headers=bearer(keys, sub))
        page2 = await client.get(
            "/api/me/scans",
            params={"limit": 2, "before": page1.json()["next_before"]},
            headers=bearer(keys, sub),
        )
        signed_out = await client.get("/api/me/scans")
    q = queue.json()
    assert set(q) == {"queued", "running", "max_concurrent", "poll_delay_s"}
    assert q["queued"] >= 2 and q["max_concurrent"] == 1
    assert made[0]["scan_id"] in {e["id"] for e in examples.json()}
    ids = [s["id"] for s in page1.json()["items"] + page2.json()["items"]]
    assert ids == [m["scan_id"] for m in reversed(made)]
    assert page2.json()["next_before"] is None
    assert signed_out.status_code == 401


# ---- estimate (pure) -----------------------------------------------------------------------


def _snapshot(running: list[float], recent: list[float]) -> repo.QueueSnapshot:
    return repo.QueueSnapshot(
        queued=0, running=len(running), running_elapsed_s=running, recent_durations_s=recent
    )


def test_estimate_start_seconds() -> None:
    estimate = repo.estimate_start_seconds
    idle = _snapshot([], [100, 120, 140])
    assert (
        estimate(position=1, snapshot=idle, slots=1, default_duration_s=300, poll_delay_s=15) == 15
    )
    busy = _snapshot([20], [100, 120, 140])  # median 120, running for 20 s
    assert (
        estimate(position=1, snapshot=busy, slots=1, default_duration_s=300, poll_delay_s=0) == 100
    )
    assert (
        estimate(position=3, snapshot=busy, slots=1, default_duration_s=300, poll_delay_s=0) == 340
    )
    assert (
        estimate(position=2, snapshot=busy, slots=2, default_duration_s=300, poll_delay_s=0) == 100
    )
    overdue = _snapshot([500], [])  # no history: default duration; overdue scans count as 0
    assert (
        estimate(position=1, snapshot=overdue, slots=1, default_duration_s=300, poll_delay_s=1) == 1
    )


async def test_spoofed_forwarded_for_does_not_dodge_the_rate_limit(
    db_pool: Any, redis_client: Any
) -> None:
    """Behind one trusted proxy only the entry it appended counts; whatever a client puts to
    the left is ignored."""
    ip = new_ip()
    async with api(db_pool, redis_client) as (client, _):
        codes = [
            (
                await client.post(
                    "/api/scans", json={"url": new_url()}, headers=anon(f"{new_ip()}, {ip}")
                )
            ).status_code
            for _ in range(4)
        ]
    assert codes == [201, 201, 201, 429]


# ---- re-scan and comparison ----------------------------------------------------------------


async def _finish(db_pool: Any, scan_id: str, *, drop: str | None = None) -> None:
    """Persist the test scan state (optionally without one finding) and mark it completed."""
    state = scan_state(scan_id=scan_id)
    if drop is not None:
        first = state.pages[0]
        kept = [e for e in first.evidence if e.id != drop]
        state = state.model_copy(
            update={"pages": [first.model_copy(update={"evidence": kept}), *state.pages[1:]]}
        )
    await PostgresRecorder(db_pool).sync(state, "final")
    await db_pool.execute(
        "update public.scans set status = 'completed', finished_at = now() where id = $1::uuid",
        scan_id,
    )


async def test_rescan_repeats_a_finished_scan_and_skips_the_cache(
    db_pool: Any, redis_client: Any
) -> None:
    ip = new_ip()
    async with api(db_pool, redis_client) as (client, _):
        url = new_url()
        first = (
            await client.post("/api/scans", json={"url": url, "pages": 3}, headers=anon(ip))
        ).json()
        body = {"url": url, "rescan_of": first["scan_id"], "rescan_slug": first["share_slug"]}
        too_early = await client.post("/api/scans", json=body, headers=anon(ip))
        await _finish(db_pool, first["scan_id"])
        again = await client.post("/api/scans", json=body, headers=anon(ip))
        cached = await client.post("/api/scans", json={"url": url, "pages": 3}, headers=anon(ip))
        no_slug = await client.post(
            "/api/scans", json={"url": url, "rescan_of": first["scan_id"]}, headers=anon(ip)
        )
        other_site = await client.post(
            "/api/scans", json=body | {"url": new_url()}, headers=anon(ip)
        )
    assert too_early.status_code == 422
    assert too_early.json()["error"]["code"] == "rescan_not_finished"
    assert again.status_code == 201 and again.json()["cached"] is False
    assert again.json()["scan_id"] != first["scan_id"] and again.json()["page_budget"] == 3
    row = await repo.get_scan(db_pool, again.json()["scan_id"])
    assert row is not None and row["rescan_of"] == first["scan_id"]
    assert cached.status_code == 200 and cached.json()["cached"] is True  # plain POSTs still hit
    assert no_slug.status_code == 404
    assert other_site.status_code == 422
    assert other_site.json()["error"]["code"] == "rescan_different_site"


async def test_compare_two_scans_of_the_same_site(db_pool: Any, redis_client: Any) -> None:
    ip = new_ip()
    async with api(db_pool, redis_client) as (client, _):
        url = new_url()
        first = await _created_for(client, url, ip)
        await _finish(db_pool, first["scan_id"])
        second = await _created_for(
            client, url, ip, rescan_of=first["scan_id"], rescan_slug=first["share_slug"]
        )
        await _finish(db_pool, second["scan_id"], drop="axe:p0:label")
        path = f"/api/scans/{second['scan_id']}/compare"
        q = {"slug": second["share_slug"], "with": first["scan_id"]}
        compared = await client.get(path, params=q | {"with_slug": first["share_slug"]})
        no_other_slug = await client.get(path, params=q)
        same = await client.get(
            path, params=q | {"with": second["scan_id"], "with_slug": second["share_slug"]}
        )
        other = await _created_for(client, new_url(), ip)
        await _finish(db_pool, other["scan_id"])
        different = await client.get(
            path, params=q | {"with": other["scan_id"], "with_slug": other["share_slug"]}
        )
        old = await _created_for(
            client, url, ip, rescan_of=first["scan_id"], rescan_slug=first["share_slug"]
        )
        await _finish(db_pool, old["scan_id"])
        await db_pool.execute(
            "update public.scans set findings_recorded = false where id = $1::uuid",
            old["scan_id"],
        )
        predates = await client.get(
            path, params=q | {"with": old["scan_id"], "with_slug": old["share_slug"]}
        )
    assert compared.status_code == 200, compared.json()
    body = compared.json()
    # either order: the older scan is "earlier"
    assert body["earlier"]["id"] == first["scan_id"] and body["later"]["id"] == second["scan_id"]
    assert body["later"]["rescan_of"] == first["scan_id"] and body["later"]["comparable"]
    assert body["pages_compared"] == ["https://example.gov/0"]
    assert [p["url"] for p in body["pages_not_compared"]] == ["https://example.gov/1"]
    counts = body["checked"]["counts"]
    # each test finding lists 1 of its 2 elements, so elements are counted, not matched
    assert counts == {"no_longer_detected": 2, "new": 0, "still_detected": 4}
    [gone] = body["checked"]["no_longer_detected"]
    assert (gone["kind"], gone["selectors"], gone["count_only"]) == ("label", ["#email"], True)
    assert no_other_slug.status_code == 404
    codes = {r.json()["error"]["code"] for r in (same, different, predates)}
    assert codes == {"compare_same_scan", "compare_different_site", "scan_predates_comparison"}


async def _created_for(
    client: httpx.AsyncClient, url: str, ip: str, **extra: Any
) -> dict[str, Any]:
    del ip  # each scan from its own visitor: the anonymous rate limit is 3 an hour
    response = await client.post("/api/scans", json={"url": url} | extra, headers=anon(new_ip()))
    assert response.status_code == 201, response.json()
    return response.json()
