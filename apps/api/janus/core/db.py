"""Postgres access (asyncpg): scans rows and the scan_events sink that drives the live UI.

Supabase's transaction pooler (pgbouncer) does not support prepared statements, so the
statement cache is disabled by default (DB_STATEMENT_CACHE_SIZE=0).
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
from datetime import UTC
from typing import Literal

import asyncpg  # pyright: ignore[reportMissingTypeStubs]

from janus.core.config import Settings
from janus.core.events import ScanEvent

log = logging.getLogger(__name__)

ScanStatus = Literal["queued", "running", "completed", "failed", "partial"]


class DatabaseNotConfiguredError(RuntimeError):
    pass


async def create_pool(settings: Settings) -> asyncpg.Pool:
    if not settings.database_url:
        raise DatabaseNotConfiguredError("DATABASE_URL is not set")
    pool = await asyncpg.create_pool(  # pyright: ignore[reportUnknownMemberType]
        dsn=settings.database_url,
        min_size=1,
        max_size=settings.db_pool_max_size,
        statement_cache_size=settings.db_statement_cache_size,
        command_timeout=settings.db_command_timeout_s,
    )
    return pool


def new_share_slug() -> str:
    return secrets.token_urlsafe(9)


async def create_scan(
    pool: asyncpg.Pool,
    *,
    scan_id: str,
    start_url: str,
    page_budget: int,
    user_id: str | None = None,
    status: ScanStatus = "running",
    normalized_url: str | None = None,
    is_example: bool = False,
    rescan_of: str | None = None,
) -> str:
    """Insert the scans row (scan_events rows reference it). Returns the share slug.
    `normalized_url` is the 24h cache key (defaults to `start_url`). Example scans are listed by
    GET /api/examples once they complete."""
    slug = new_share_slug()
    await pool.execute(  # pyright: ignore[reportUnknownMemberType]
        """
        insert into public.scans (id, user_id, start_url, normalized_url, status, page_budget,
                                  share_slug, started_at, is_example, rescan_of)
        values ($1::uuid, $2::uuid, $3, $4, $5, $6, $7,
                case when $5 = 'running' then now() end, $8, $9::uuid)
        """,
        scan_id,
        user_id,
        start_url,
        normalized_url or start_url,
        status,
        page_budget,
        slug,
        is_example,
        rescan_of,
    )
    return slug


async def finish_scan(
    pool: asyncpg.Pool,
    *,
    scan_id: str,
    status: ScanStatus,
    tokens_used: int = 0,
    cost_estimate_usd: float = 0.0,
    error: str | None = None,
) -> None:
    await pool.execute(  # pyright: ignore[reportUnknownMemberType]
        """
        update public.scans
           set status = $2, tokens_used = $3, cost_estimate_usd = $4, error = $5,
               finished_at = now()
         where id = $1::uuid
        """,
        scan_id,
        status,
        tokens_used,
        round(cost_estimate_usd, 4),
        error,
    )


class PostgresEventSink:
    """Appends each ScanEvent to scan_events. A failed insert is logged, never fatal: losing
    one progress row must not fail an otherwise good scan.

    Inserts from one process are serialized, so their bigserial ids commit in order. The SSE
    endpoint reads `id > cursor`; without this, a row that got a lower id but committed after a
    higher one could be skipped by a reader that already moved past it."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool
        self._lock = asyncio.Lock()
        self.failures = 0

    async def __call__(self, event: ScanEvent) -> None:
        async with self._lock:
            await self._insert(event)

    async def _insert(self, event: ScanEvent) -> None:
        try:
            await self._pool.execute(  # pyright: ignore[reportUnknownMemberType]
                """
                insert into public.scan_events (scan_id, ts, type, agent, payload)
                values ($1::uuid, $2, $3, $4, $5::jsonb)
                """,
                event.scan_id,
                event.ts if event.ts.tzinfo else event.ts.replace(tzinfo=UTC),
                event.type,
                event.agent,
                json.dumps(event.payload, default=str),
            )
        except (asyncpg.PostgresError, OSError, TimeoutError) as exc:
            self.failures += 1
            log.warning("scan_events insert failed (%s): %s", type(exc).__name__, exc)
