"""Report PDF export: cache, render lock and rendering (GET /api/scans/{id}/report.pdf).

- Cache: one PDF per report version at `<scan_id>/report-<digest>.pdf` in the private evidence
  bucket. The digest covers the report, the cover sheet and PRINT_VERSION, so a changed report
  or layout is rendered again; older versions of the same scan are deleted after an upload.
  Anonymous scans' PDFs share the scan's prefix, so evidence retention removes them with the
  screenshots (the next request renders again).
- Render lock: one render at a time across every API process (Redis SET NX with a TTL,
  released by compare-and-delete). Chromium runs as a child process and the API's event loop
  keeps serving other requests; scans run in the worker and are never waited on.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from redis.exceptions import RedisError

from janus.core.config import Settings
from janus.core.persist import evidence_object_path
from janus.core.storage import StorageError, SupabaseStorage
from janus.models.report import Report
from janus.report_print import (
    PrintMeta,
    Screenshot,
    footer_template,
    print_html,
    screenshot_paths,
)
from janus.tools.pdf import PdfRenderError, html_to_pdf

log = logging.getLogger(__name__)

LOCK_KEY = "janus:pdf:render"
_RELEASE = """
if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end
return 0
"""


def pdf_object_path(scan_id: str, digest: str) -> str:
    return f"{scan_id}/report-{digest}.pdf"


class LockUnavailableError(Exception):
    """Redis could not be reached: rendering fails closed."""


class RenderLock:
    """A global semaphore of 1 over Redis. `hold()` yields False if the wait ran out."""

    def __init__(self, redis: Any, *, ttl_s: float, wait_s: float, poll_s: float = 0.25) -> None:
        self._redis = redis
        self._ttl_ms = max(1, int(ttl_s * 1000))
        self._wait_s = wait_s
        self._poll_s = poll_s

    @asynccontextmanager
    async def hold(self) -> AsyncGenerator[bool]:
        token = uuid.uuid4().hex
        deadline = time.monotonic() + self._wait_s
        acquired = False
        try:
            while True:
                if await self._redis.set(LOCK_KEY, token, nx=True, px=self._ttl_ms):
                    acquired = True
                    break
                if time.monotonic() >= deadline:
                    break
                await asyncio.sleep(self._poll_s)
        except (RedisError, OSError, TimeoutError) as exc:
            raise LockUnavailableError(type(exc).__name__) from exc
        try:
            yield acquired
        finally:
            if acquired:
                try:
                    await self._redis.eval(_RELEASE, 1, LOCK_KEY, token)
                except (RedisError, OSError, TimeoutError):
                    pass  # the TTL frees it


async def cached_pdf(storage: SupabaseStorage, object_path: str) -> bytes | None:
    try:
        data = await storage.download(object_path)
    except StorageError as exc:  # a broken cache is a miss, not an error
        log.warning("report pdf cache read failed: %s", exc)
        return None
    return data if data and data.startswith(b"%PDF-") else None


async def load_screenshots(
    storage: SupabaseStorage | None, scan_id: str, report: Report, settings: Settings
) -> dict[str, Screenshot]:
    """The corrections' screenshots that still exist (anonymous scans' are purged after
    EVIDENCE_RETENTION_DAYS_ANON). Missing or oversized ones are left out."""
    if storage is None:
        return {}
    paths = screenshot_paths(report, settings.pdf_max_screenshots)

    async def one(path: str) -> Screenshot | None:
        try:
            data = await storage.download(
                evidence_object_path(scan_id, path), max_bytes=settings.pdf_max_screenshot_bytes
            )
        except StorageError as exc:
            log.warning("report pdf screenshot skipped: %s", exc)
            return None
        if data is None or not data.startswith(b"\x89PNG\r\n\x1a\n"):
            return None
        return Screenshot(path=path, png=data)

    shots = await asyncio.gather(*(one(p) for p in paths))
    return {s.path: s for s in shots if s is not None}


async def render_report_pdf(
    report: Report, meta: PrintMeta, screenshots: dict[str, Screenshot], settings: Settings
) -> bytes:
    """Raises PdfRenderError."""
    started = time.monotonic()
    result = await html_to_pdf(
        print_html(report, meta, screenshots),
        footer_html=footer_template(meta),
        timeout_s=settings.pdf_render_timeout_s,
    )
    if result.blocked_requests:  # our own page never asks for anything: a bug, but harmless
        log.warning("report pdf: %d requests blocked", len(result.blocked_requests))
    log.info(
        "report pdf rendered for %s: %d bytes in %.1f s",
        meta.scan_id,
        len(result.pdf),
        time.monotonic() - started,
    )
    return result.pdf


async def store_pdf(storage: SupabaseStorage, scan_id: str, object_path: str, data: bytes) -> None:
    """Cache the PDF and drop older versions of this scan's PDF (best effort)."""
    try:
        await storage.upload_bytes(object_path, data, "application/pdf")
        stale = [
            p
            for p in await storage.list_prefix(scan_id)
            if p != object_path and p.startswith(f"{scan_id}/report-") and p.endswith(".pdf")
        ]
        await storage.delete(stale)
    except StorageError as exc:
        log.warning("report pdf cache write failed: %s", exc)


__all__ = [
    "LockUnavailableError",
    "PdfRenderError",
    "RenderLock",
    "cached_pdf",
    "load_screenshots",
    "pdf_object_path",
    "render_report_pdf",
    "store_pdf",
]
