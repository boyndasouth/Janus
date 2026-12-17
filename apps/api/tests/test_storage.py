"""Supabase Storage client and evidence retention (httpx MockTransport; no network)."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest

from janus.core.config import Settings
from janus.core.db import create_scan
from janus.core.persist import PostgresRecorder
from janus.core.retention import purge_anonymous_evidence
from janus.core.storage import StorageError, SupabaseStorage
from tests.test_persist import _with_evidence  # pyright: ignore[reportPrivateUsage]
from tests.test_report import scan_state

BASE = "https://ref.supabase.co/storage/v1"


def _settings() -> Settings:
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        supabase_url="https://ref.supabase.co/",
        supabase_service_role_key="sb_secret_test",
        evidence_bucket="evidence",
    )


class Recorder:
    def __init__(self, responses: list[httpx.Response]) -> None:
        self.requests: list[httpx.Request] = []
        self._responses = responses

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._responses.pop(0)


def _storage(*responses: httpx.Response) -> tuple[SupabaseStorage, Recorder]:
    recorder = Recorder(list(responses))
    client = httpx.AsyncClient(transport=httpx.MockTransport(recorder))
    return SupabaseStorage(client, _settings()), recorder


def test_requires_url_and_key() -> None:
    with pytest.raises(StorageError):
        SupabaseStorage(httpx.AsyncClient(), Settings(_env_file=None))  # pyright: ignore[reportCallIssue]


async def test_ensure_bucket_creates_private_bucket_once() -> None:
    storage, rec = _storage(
        httpx.Response(200, json={"name": "evidence"}),
        httpx.Response(400, json={"statusCode": "409", "error": "Duplicate",
                                  "message": "The resource already exists"}),
    )  # fmt: skip
    assert await storage.ensure_bucket() is True
    assert await storage.ensure_bucket() is False
    first = rec.requests[0]
    assert (first.method, str(first.url)) == ("POST", f"{BASE}/bucket")
    assert json.loads(first.content) == {"id": "evidence", "name": "evidence", "public": False}
    # Only the apikey header: the sb_secret key is not a JWT.
    assert first.headers["apikey"] == "sb_secret_test" and "authorization" not in first.headers


async def test_ensure_bucket_raises_on_auth_error() -> None:
    storage, _ = _storage(httpx.Response(403, json={"message": "Invalid API key"}))
    with pytest.raises(StorageError, match="403"):
        await storage.ensure_bucket()


async def test_upload_upserts_png(tmp_path: Path) -> None:
    shot = tmp_path / "c1-a1-p0-before.png"
    shot.write_bytes(b"\x89PNG")
    storage, rec = _storage(httpx.Response(200, json={"Key": "evidence/s1/x.png"}))
    await storage.upload("s1/c1-a1-p0-before.png", shot)
    [req] = rec.requests
    assert str(req.url) == f"{BASE}/object/evidence/s1/c1-a1-p0-before.png"
    assert req.headers["x-upsert"] == "true" and req.headers["content-type"] == "image/png"
    assert req.content == b"\x89PNG"


async def test_upload_bytes_sets_the_content_type() -> None:
    storage, rec = _storage(httpx.Response(200, json={"Key": "evidence/s1/report-ab.pdf"}))
    await storage.upload_bytes("s1/report-ab.pdf", b"%PDF-1.4", "application/pdf")
    [req] = rec.requests
    assert str(req.url) == f"{BASE}/object/evidence/s1/report-ab.pdf"
    assert req.headers["content-type"] == "application/pdf" and req.content == b"%PDF-1.4"


async def test_download_reads_the_private_bucket() -> None:
    storage, rec = _storage(
        httpx.Response(200, content=b"%PDF-1.4"),
        httpx.Response(400, json={"statusCode": "404", "error": "not_found",
                                  "message": "Object not found"}),
        httpx.Response(404, json={"statusCode": "404", "error": "not_found",
                                  "message": "Object not found"}),
        httpx.Response(200, content=b"x" * 11),
        httpx.Response(500, text="boom"),
    )  # fmt: skip
    assert await storage.download("s1/report-ab.pdf") == b"%PDF-1.4"
    assert str(rec.requests[0].url) == f"{BASE}/object/authenticated/evidence/s1/report-ab.pdf"
    assert rec.requests[0].method == "GET"
    assert await storage.download("s1/missing.pdf") is None
    assert await storage.download("s1/missing.pdf") is None
    with pytest.raises(StorageError, match="larger than 10"):
        await storage.download("s1/big.png", max_bytes=10)
    with pytest.raises(StorageError, match="500"):
        await storage.download("s1/x.png")


async def test_upload_failure_raises(tmp_path: Path) -> None:
    shot = tmp_path / "x.png"
    shot.write_bytes(b"png")
    storage, _ = _storage(httpx.Response(413, text="Payload too large"))
    with pytest.raises(StorageError, match="413"):
        await storage.upload("s1/x.png", shot)


async def test_sign_batches_and_resolves_urls() -> None:
    storage, rec = _storage(
        httpx.Response(200, json=[
            {"path": "s1/a.png", "signedURL": "/object/sign/evidence/s1/a.png?token=t1",
             "error": None},
            {"path": "s1/gone.png", "signedURL": None, "error": "Either the object does not exist"},
        ])
    )  # fmt: skip
    signed = await storage.sign(["s1/a.png", "s1/gone.png"], ttl_s=600)
    assert signed == {
        "s1/a.png": f"{BASE}/object/sign/evidence/s1/a.png?token=t1",
        "s1/gone.png": None,
    }
    [req] = rec.requests
    assert json.loads(req.content) == {"expiresIn": 600, "paths": ["s1/a.png", "s1/gone.png"]}
    assert await storage.sign([], ttl_s=600) == {}  # no request for nothing


async def test_list_and_delete() -> None:
    storage, rec = _storage(
        httpx.Response(200, json=[{"name": "a.png", "id": "1"}, {"name": "sub", "id": None}]),
        httpx.Response(200, json=[]),
    )
    paths = await storage.list_prefix("s1")
    assert paths == ["s1/a.png"]
    await storage.delete(paths)
    assert rec.requests[1].method == "DELETE"
    assert json.loads(rec.requests[1].content) == {"prefixes": ["s1/a.png"]}


class FakeStorage:
    def __init__(self, objects: dict[str, list[str]]) -> None:
        self.objects = objects
        self.deleted: list[str] = []

    async def list_prefix(self, prefix: str, limit: int = 1000) -> list[str]:
        return [f"{prefix}/{n}" for n in self.objects.get(prefix, [])]

    async def delete(self, object_paths: list[str]) -> None:
        self.deleted.extend(object_paths)


@pytest.mark.db
async def test_purge_removes_only_old_anonymous_evidence(db_pool: Any, tmp_path: Path) -> None:
    shot = tmp_path / "x-before.png"
    shot.write_bytes(b"png")
    ids = {name: str(uuid.uuid4()) for name in ("old_anon", "new_anon", "old_owned")}
    await db_pool.execute(
        "insert into auth.users (id) values ($1::uuid) on conflict do nothing",
        "00000000-0000-0000-0000-0000000000aa",
    )
    for name, scan_id in ids.items():
        await create_scan(
            db_pool,
            scan_id=scan_id,
            start_url="https://example.gov/",
            page_budget=2,
            user_id="00000000-0000-0000-0000-0000000000aa" if name == "old_owned" else None,
        )
        await PostgresRecorder(db_pool).sync(
            _with_evidence(scan_state(scan_id=scan_id), [shot]), "final"
        )
        if name.startswith("old"):
            await db_pool.execute(
                "update public.scans set created_at = now() - interval '8 days'"
                " where id = $1::uuid",
                scan_id,
            )
    storage = FakeStorage({scan_id: ["x-before.png"] for scan_id in ids.values()})
    deleted = await purge_anonymous_evidence(db_pool, storage, days=7)  # pyright: ignore[reportArgumentType]
    assert deleted == 1 and storage.deleted == [f"{ids['old_anon']}/x-before.png"]
    rows = {
        str(r["scan_id"]): r["evidence_url"]
        for r in await db_pool.fetch(
            "select c.scan_id, v.evidence_url from public.verifications v"
            " join public.fix_proposals p on p.id = v.proposal_id"
            " join public.issue_clusters c on c.id = p.cluster_id"
            " where c.scan_id = any($1::uuid[])",
            list(ids.values()),
        )
    }
    assert rows[ids["old_anon"]] is None
    assert rows[ids["new_anon"]] and rows[ids["old_owned"]]
