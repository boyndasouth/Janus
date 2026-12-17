"""GET /api/scans/{id}/report.pdf against the real migrations (test-db) and Redis: access like
the report, 409 until there is a report, one render per report version (cached in storage),
fresh renders counted against the scan rate limit, the global render lock, and failures."""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest

from janus.agents.report import deterministic_report
from janus.core.config import Settings
from janus.core.persist import PostgresRecorder
from janus.core.ratelimit import ip_key
from janus.core.report_pdf import LOCK_KEY
from janus.core.storage import StorageError
from janus.models.report import Report
from janus.report_print import PrintMeta, Screenshot
from janus.routes.deps import Resources
from janus.tools.pdf import PdfRenderError
from tests.api_support import USER_A, Keys, api_settings, app_with, client_for, make_resources
from tests.test_api_scans import (
    _ensure_users,  # pyright: ignore[reportPrivateUsage]
    anon,
    bearer,
    fake_resolver,
    new_ip,
    new_url,
)
from tests.test_persist import _with_evidence  # pyright: ignore[reportPrivateUsage]
from tests.test_report import scan_state

pytestmark = [pytest.mark.db, pytest.mark.redis]

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8cfc0f01f0005000201e2a6d9ea0000000049454e44ae426082"
)


class MemoryStorage:
    """The evidence bucket in memory (download/upload/list/delete/sign)."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.downloads: list[str] = []
        self.broken = False

    async def sign(self, object_paths: list[str], ttl_s: int) -> dict[str, str | None]:
        return {p: f"https://signed.test/{p}" for p in object_paths}

    async def download(self, object_path: str, *, max_bytes: int | None = None) -> bytes | None:
        self.downloads.append(object_path)
        if self.broken:
            raise StorageError("down")
        data = self.objects.get(object_path)
        if data is not None and max_bytes is not None and len(data) > max_bytes:
            raise StorageError("too large")
        return data

    async def upload_bytes(self, object_path: str, data: bytes, content_type: str) -> None:
        if self.broken:
            raise StorageError("down")
        self.objects[object_path] = data

    async def list_prefix(self, prefix: str, limit: int = 1000) -> list[str]:
        return [p for p in self.objects if p.startswith(f"{prefix}/")]

    async def delete(self, object_paths: list[str]) -> None:
        for p in object_paths:
            self.objects.pop(p, None)


class FakeRender:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[dict[str, Screenshot]] = []
        self.fail = fail

    async def __call__(
        self, report: Report, meta: PrintMeta, shots: dict[str, Screenshot], settings: Settings
    ) -> bytes:
        self.calls.append(shots)
        if self.fail:
            raise PdfRenderError("browser error: TargetClosedError")
        return b"%PDF-1.4 fake " + report.disclaimer.encode()[:20]


@asynccontextmanager
async def api(
    db_pool: Any, redis_client: Any, storage: Any, keys: Keys | None = None, **settings: Any
) -> AsyncGenerator[tuple[httpx.AsyncClient, Resources]]:
    settings = {"max_queue_depth": 1_000_000} | settings
    resources = make_resources(
        api_settings(trusted_proxy_hops=1, **settings),
        keys=keys,
        pool=db_pool,
        redis=redis_client,
        resolver=fake_resolver,
        storage=storage,
    )
    async with client_for(app_with(resources)) as client:
        yield client, resources


async def finished_scan(
    client: httpx.AsyncClient,
    db_pool: Any,
    storage: MemoryStorage,
    tmp_path: Path,
    headers: dict[str, str] | None = None,
    *,
    status: str = "completed",
    with_report: bool = True,
) -> dict[str, Any]:
    response = await client.post(
        "/api/scans", json={"url": new_url()}, headers=headers or anon(new_ip())
    )
    assert response.status_code == 201, response.json()
    created = response.json()
    scan_id = created["scan_id"]
    if with_report:
        before, after = tmp_path / "c1-a2-p0-before.png", tmp_path / "c1-a2-p0-after.png"
        state = _with_evidence(scan_state(scan_id=scan_id), [before, after])
        state = state.model_copy(update={"report": deterministic_report(state)})
        await PostgresRecorder(db_pool).sync(state, "final")
        for shot in (before, after):
            storage.objects[f"{scan_id}/{shot.name}"] = PNG
    await db_pool.execute(
        "update public.scans set status = $2, finished_at = now() where id = $1::uuid",
        scan_id,
        status,
    )
    return created


def pdf_url(created: dict[str, Any]) -> str:
    return f"/api/scans/{created['scan_id']}/report.pdf"


async def used(redis_client: Any, ip: str) -> int:
    return int(await redis_client.zcard(ip_key(ip, "test-salt")))


async def test_pdf_follows_the_report_access_rule(
    db_pool: Any, redis_client: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _ensure_users(db_pool)
    keys = Keys()
    storage = MemoryStorage()
    monkeypatch.setattr("janus.routes.scans.render_report_pdf", FakeRender())
    async with api(db_pool, redis_client, storage, keys) as (client, _):
        mine = await finished_scan(
            client, db_pool, storage, tmp_path, bearer(keys) | anon(new_ip())
        )
        url = pdf_url(mine)
        ip = anon(new_ip())
        codes = {
            "none": (await client.get(url, headers=ip)).status_code,
            "wrong_slug": (
                await client.get(url, params={"slug": "x" * 12}, headers=ip)
            ).status_code,
            "other_user": (
                await client.get(url, headers=bearer(keys, str(uuid.uuid4())) | ip)
            ).status_code,
            "slug": (
                await client.get(url, params={"slug": mine["share_slug"]}, headers=ip)
            ).status_code,
            "owner": (await client.get(url, headers=bearer(keys, USER_A) | ip)).status_code,
        }
    assert codes == {"none": 404, "wrong_slug": 404, "other_user": 404, "slug": 200, "owner": 200}


@pytest.mark.parametrize(
    ("status", "with_report", "code"),
    [
        ("queued", False, "report_not_ready"),
        ("running", True, "report_not_ready"),
        ("failed", False, "report_unavailable"),
        ("completed", False, "report_unavailable"),
    ],
)
async def test_no_report_no_pdf(
    db_pool: Any,
    redis_client: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    status: str,
    with_report: bool,
    code: str,
) -> None:
    render = FakeRender()
    monkeypatch.setattr("janus.routes.scans.render_report_pdf", render)
    storage = MemoryStorage()
    async with api(db_pool, redis_client, storage) as (client, _):
        created = await finished_scan(
            client, db_pool, storage, tmp_path, status=status, with_report=with_report
        )
        ip = new_ip()
        response = await client.get(
            pdf_url(created), params={"slug": created["share_slug"]}, headers=anon(ip)
        )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == code
    assert render.calls == [] and await used(redis_client, ip) == 0


async def test_rendered_once_then_served_from_the_cache(
    db_pool: Any, redis_client: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    render = FakeRender()
    monkeypatch.setattr("janus.routes.scans.render_report_pdf", render)
    storage = MemoryStorage()
    ip = new_ip()
    async with api(db_pool, redis_client, storage, rate_limit_anon_per_hour=1) as (client, _):
        created = await finished_scan(client, db_pool, storage, tmp_path)
        q = {"slug": created["share_slug"]}
        first = await client.get(pdf_url(created), params=q, headers=anon(ip))
        second = await client.get(pdf_url(created), params=q, headers=anon(ip))
    assert first.status_code == second.status_code == 200
    assert first.content == second.content and first.content.startswith(b"%PDF-")
    assert first.headers["content-type"] == "application/pdf"
    disposition = first.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="janus-inspectors-file-JNS-')
    assert first.headers["cache-control"] == "private, no-store"
    assert len(render.calls) == 1, "the second request is served from the cache"
    assert sorted(render.calls[0]) == sorted(
        str(tmp_path / n) for n in ("c1-a2-p0-before.png", "c1-a2-p0-after.png")
    ), "the corrections' screenshots are embedded"
    pdfs = [p for p in storage.objects if p.endswith(".pdf")]
    assert len(pdfs) == 1 and pdfs[0].startswith(f"{created['scan_id']}/report-")
    assert await used(redis_client, ip) == 1, "only the fresh render counted"


async def test_changed_report_renders_again_and_counts(
    db_pool: Any, redis_client: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    render = FakeRender()
    monkeypatch.setattr("janus.routes.scans.render_report_pdf", render)
    storage = MemoryStorage()
    ip = new_ip()
    async with api(db_pool, redis_client, storage, rate_limit_anon_per_hour=1) as (client, _):
        created = await finished_scan(client, db_pool, storage, tmp_path)
        q = {"slug": created["share_slug"]}
        first = await client.get(pdf_url(created), params=q, headers=anon(ip))
        await db_pool.execute(
            """update public.reports set body = jsonb_set(body, '{score_after}', '99')
                where scan_id = $1::uuid""",
            created["scan_id"],
        )
        limited = await client.get(pdf_url(created), params=q, headers=anon(ip))
        other = await client.get(pdf_url(created), params=q, headers=anon(new_ip()))
    assert first.status_code == 200
    assert limited.status_code == 429 and limited.headers["retry-after"]
    body = limited.json()["error"]
    assert (
        body["code"] == "rate_limited" and "counts toward the limit of 1 scans" in body["message"]
    )
    assert other.status_code == 200 and len(render.calls) == 2
    pdfs = [p for p in storage.objects if p.endswith(".pdf")]
    assert len(pdfs) == 1, "the older version is deleted"


async def test_busy_lock_is_503_and_refunds(
    db_pool: Any, redis_client: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    render = FakeRender()
    monkeypatch.setattr("janus.routes.scans.render_report_pdf", render)
    storage = MemoryStorage()
    ip = new_ip()
    async with api(db_pool, redis_client, storage, pdf_lock_wait_s=0.3) as (client, _):
        created = await finished_scan(client, db_pool, storage, tmp_path)
        await redis_client.set(LOCK_KEY, "another-render", px=10_000)
        busy = await client.get(
            pdf_url(created), params={"slug": created["share_slug"]}, headers=anon(ip)
        )
        await redis_client.delete(LOCK_KEY)
        after = await client.get(
            pdf_url(created), params={"slug": created["share_slug"]}, headers=anon(ip)
        )
    assert busy.status_code == 503 and busy.json()["error"]["code"] == "pdf_busy"
    assert busy.headers["retry-after"] == "10"
    assert after.status_code == 200 and len(render.calls) == 1
    assert await used(redis_client, ip) == 1, "the refused request was refunded"
    assert await redis_client.get(LOCK_KEY) is None, "the lock is released"


async def test_render_failure_is_503_and_refunds(
    db_pool: Any, redis_client: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("janus.routes.scans.render_report_pdf", FakeRender(fail=True))
    storage = MemoryStorage()
    ip = new_ip()
    async with api(db_pool, redis_client, storage) as (client, _):
        created = await finished_scan(client, db_pool, storage, tmp_path)
        response = await client.get(
            pdf_url(created), params={"slug": created["share_slug"]}, headers=anon(ip)
        )
    assert response.status_code == 503
    error = response.json()["error"]
    assert error == {
        "code": "pdf_failed",
        "message": "The PDF could not be prepared. Try again in a minute.",
    }
    assert "TargetClosed" not in response.text
    assert await used(redis_client, ip) == 0
    assert not [p for p in storage.objects if p.endswith(".pdf")]


async def test_broken_storage_still_serves_a_pdf(
    db_pool: Any, redis_client: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    render = FakeRender()
    monkeypatch.setattr("janus.routes.scans.render_report_pdf", render)
    storage = MemoryStorage()
    async with api(db_pool, redis_client, storage) as (client, _):
        created = await finished_scan(client, db_pool, storage, tmp_path)
        storage.broken = True
        response = await client.get(
            pdf_url(created), params={"slug": created["share_slug"]}, headers=anon(new_ip())
        )
    assert response.status_code == 200 and response.content.startswith(b"%PDF-")
    assert render.calls == [{}], "no screenshots, but the file is still printed"


@pytest.mark.browser
async def test_real_render_end_to_end(db_pool: Any, redis_client: Any, tmp_path: Path) -> None:
    storage = MemoryStorage()
    async with api(db_pool, redis_client, storage) as (client, _):
        created = await finished_scan(client, db_pool, storage, tmp_path)
        response = await client.get(
            pdf_url(created), params={"slug": created["share_slug"]}, headers=anon(new_ip())
        )
    assert response.status_code == 200
    pdf = response.content
    assert pdf.startswith(b"%PDF-") and b"/StructTreeRoot" in pdf and b"/Outlines" in pdf
    assert pdf.count(b"/Alt (") == 2
    assert [p for p in storage.objects if p.endswith(".pdf")]
