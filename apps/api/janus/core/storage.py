"""Supabase Storage for evidence screenshots and report PDFs (private bucket, signed URLs).

Plain REST calls over httpx with the server-side secret key in the `apikey` header (the
`sb_secret_…` key works without a JWT; verified 2026-12-02, docs/DECISIONS.md). Object paths are
`<scan_id>/<file>` (report PDFs: `<scan_id>/report-<digest>.pdf`, read by the API itself); the
API signs screenshots on read, so the bucket never needs public access.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, cast
from urllib.parse import quote

import httpx

from janus.core.config import Settings


class StorageError(Exception):
    pass


class SupabaseStorage:
    def __init__(self, client: httpx.AsyncClient, settings: Settings) -> None:
        if not settings.supabase_url or not settings.supabase_service_role_key:
            raise StorageError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required")
        self._client = client
        self._base = f"{settings.supabase_url}/storage/v1"
        self._bucket = settings.evidence_bucket
        self._headers = {"apikey": settings.supabase_service_role_key}
        self._timeout = settings.supabase_http_timeout_s

    @property
    def bucket(self) -> str:
        return self._bucket

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        headers = self._headers | cast(dict[str, str], kwargs.pop("headers", {}))
        return await self._client.request(
            method, f"{self._base}{path}", headers=headers, timeout=self._timeout, **kwargs
        )

    @staticmethod
    def _check(response: httpx.Response, what: str) -> None:
        if response.status_code >= 400:
            raise StorageError(f"{what} failed: HTTP {response.status_code} {response.text[:200]}")

    async def ensure_bucket(self) -> bool:
        """Create the private bucket if it does not exist. Returns True if it was created."""
        response = await self._request(
            "POST", "/bucket", json={"id": self._bucket, "name": self._bucket, "public": False}
        )
        if response.status_code < 400:
            return True
        body = response.text.lower()
        if response.status_code == 409 or "already exists" in body or "duplicate" in body:
            return False
        self._check(response, "create bucket")
        return False

    async def upload(self, object_path: str, local_path: Path) -> None:
        data = await asyncio.to_thread(local_path.read_bytes)
        await self.upload_bytes(object_path, data, "image/png")

    async def upload_bytes(self, object_path: str, data: bytes, content_type: str) -> None:
        response = await self._request(
            "POST",
            f"/object/{self._bucket}/{quote(object_path)}",
            content=data,
            headers={"content-type": content_type, "x-upsert": "true"},
        )
        self._check(response, f"upload {object_path}")

    async def download(self, object_path: str, *, max_bytes: int | None = None) -> bytes | None:
        """An object's bytes (authenticated read of the private bucket), or None if it does
        not exist. An object larger than `max_bytes` is refused (StorageError)."""
        response = await self._request(
            "GET", f"/object/authenticated/{self._bucket}/{quote(object_path)}"
        )
        # Supabase answers a missing object with 400 {"statusCode": "404"} or a plain 404.
        if response.status_code == 404 or (
            response.status_code == 400 and "not_found" in response.text.lower().replace(" ", "_")
        ):
            return None
        self._check(response, f"download {object_path}")
        if max_bytes is not None and len(response.content) > max_bytes:
            raise StorageError(f"download {object_path}: larger than {max_bytes} bytes")
        return response.content

    async def sign(self, object_paths: list[str], ttl_s: int) -> dict[str, str | None]:
        """Signed URLs for many objects in one request. Missing objects map to None."""
        if not object_paths:
            return {}
        response = await self._request(
            "POST",
            f"/object/sign/{self._bucket}",
            json={"expiresIn": ttl_s, "paths": object_paths},
        )
        self._check(response, "sign")
        signed: dict[str, str | None] = dict.fromkeys(object_paths)
        for item in cast(list[dict[str, Any]], response.json()):
            path, url = item.get("path"), item.get("signedURL")
            if isinstance(path, str) and isinstance(url, str) and not item.get("error"):
                signed[path] = f"{self._base}{url}" if url.startswith("/") else url
        return signed

    async def list_prefix(self, prefix: str, limit: int = 1000) -> list[str]:
        """Object paths directly under `prefix/` (one scan's screenshots)."""
        response = await self._request(
            "POST",
            f"/object/list/{self._bucket}",
            json={"prefix": prefix, "limit": limit, "offset": 0},
        )
        self._check(response, f"list {prefix}")
        names = [
            item["name"]
            for item in cast(list[dict[str, Any]], response.json())
            if isinstance(item.get("name"), str) and item.get("id")  # folders have no id
        ]
        return [f"{prefix}/{name}" for name in names]

    async def delete(self, object_paths: list[str]) -> None:
        if not object_paths:
            return
        response = await self._request(
            "DELETE", f"/object/{self._bucket}", json={"prefixes": object_paths}
        )
        self._check(response, "delete")
