"""SQL the API runs (asyncpg). The API connects with the service role, so access rules (owner or
share slug) are enforced in `routes/` before any of these results are returned."""

from __future__ import annotations

import json
import statistics
from dataclasses import dataclass
from datetime import datetime
from typing import Any

# Fixed column list interpolated into queries (never user input; all values are $n parameters).
SCAN_COLUMNS = """
    s.id::text as id, s.user_id::text as user_id, s.start_url, s.normalized_url, s.status,
    s.page_budget, s.score_before, s.score_after, s.tokens_used, s.error, s.is_example,
    s.share_slug, s.created_at, s.started_at, s.finished_at, s.rescan_of::text as rescan_of,
    s.findings_recorded
"""
ACTIVE_STATUSES = ("queued", "running")
REUSABLE_STATUSES = ("queued", "running", "completed", "partial")


def _dict(record: Any) -> dict[str, Any]:
    return dict(record) if record is not None else {}


async def get_scan(pool: Any, scan_id: str) -> dict[str, Any] | None:
    row = await pool.fetchrow(
        f"select {SCAN_COLUMNS} from public.scans s where s.id = $1::uuid",  # noqa: S608
        scan_id,
    )
    return _dict(row) or None


async def get_scan_by_slug(pool: Any, slug: str) -> dict[str, Any] | None:
    row = await pool.fetchrow(
        f"select {SCAN_COLUMNS} from public.scans s where s.share_slug = $1",  # noqa: S608
        slug,
    )
    return _dict(row) or None


async def find_cached_scan(
    pool: Any, *, normalized_url: str, hours: float, min_pages: int, user_id: str | None
) -> dict[str, Any] | None:
    """The newest reusable scan of the same URL within the cache window that covers at least
    `min_pages`. Only anonymous scans or the caller's own are reused: another user's scan is
    never handed out (its share link is theirs to give)."""
    row = await pool.fetchrow(
        f"""
        select {SCAN_COLUMNS} from public.scans s
         where s.normalized_url = $1
           and s.created_at > now() - make_interval(secs => $2)
           and s.status = any($3::text[])
           and s.page_budget >= $4
           and (s.user_id is null or s.user_id = $5::uuid)
         order by s.created_at desc
         limit 1
        """,  # noqa: S608
        normalized_url,
        hours * 3600,
        list(REUSABLE_STATUSES),
        min_pages,
        user_id,
    )
    return _dict(row) or None


@dataclass(frozen=True)
class QueueSnapshot:
    queued: int
    running: int
    running_elapsed_s: list[float]
    """Seconds each running scan has been going."""
    recent_durations_s: list[float]
    """Durations of recently finished scans (newest first)."""


async def queue_snapshot(pool: Any, *, sample: int = 20) -> QueueSnapshot:
    counts = await pool.fetchrow(
        """
        select count(*) filter (where status = 'queued') as queued,
               count(*) filter (where status = 'running') as running
          from public.scans where status = any($1::text[])
        """,
        list(ACTIVE_STATUSES),
    )
    running = await pool.fetch(
        """
        select extract(epoch from now() - coalesce(started_at, created_at))::float8 as elapsed
          from public.scans where status = 'running'
        """
    )
    recent = await pool.fetch(
        """
        select extract(epoch from finished_at - started_at)::float8 as seconds
          from public.scans
         where finished_at is not null and started_at is not null
           and status in ('completed', 'partial')
         order by finished_at desc
         limit $1
        """,
        sample,
    )
    return QueueSnapshot(
        queued=int(counts["queued"]),
        running=int(counts["running"]),
        running_elapsed_s=[float(r["elapsed"]) for r in running],
        recent_durations_s=[float(r["seconds"]) for r in recent],
    )


async def queue_position(pool: Any, *, created_at: datetime) -> int:
    """1-based place in line among queued scans (oldest first)."""
    ahead = await pool.fetchval(
        "select count(*) from public.scans where status = 'queued' and created_at < $1",
        created_at,
    )
    return int(ahead) + 1


def estimate_start_seconds(
    *,
    position: int,
    snapshot: QueueSnapshot,
    slots: int,
    default_duration_s: float,
    poll_delay_s: float,
) -> int:
    """Rough wait before a queued scan starts: scans ahead of it fill `slots` workers, each
    taking the median recent duration; running scans need their remaining median time. Plus
    one queue poll interval (the worker may be between polls)."""
    durations = snapshot.recent_durations_s
    typical = statistics.median(durations) if durations else default_duration_s
    slots = max(1, slots)
    free_at = sorted(max(0.0, typical - e) for e in snapshot.running_elapsed_s)[:slots]
    free_at += [0.0] * (slots - len(free_at))
    for _ in range(max(0, position - 1)):
        free_at.sort()
        free_at[0] += typical
    return round(min(free_at) + poll_delay_s)


async def user_scans(
    pool: Any, *, user_id: str, limit: int, before: datetime | None
) -> list[dict[str, Any]]:
    rows = await pool.fetch(
        f"""
        select {SCAN_COLUMNS} from public.scans s
         where s.user_id = $1::uuid and ($2::timestamptz is null or s.created_at < $2)
         order by s.created_at desc
         limit $3
        """,  # noqa: S608
        user_id,
        before,
        limit,
    )
    return [_dict(r) for r in rows]


async def example_scans(pool: Any, *, limit: int = 10) -> list[dict[str, Any]]:
    rows = await pool.fetch(
        f"""
        select distinct on (s.normalized_url) {SCAN_COLUMNS} from public.scans s
         where s.is_example and s.status in ('completed', 'partial')
         order by s.normalized_url, s.created_at desc
         limit $1
        """,  # noqa: S608
        limit,
    )
    return [_dict(r) for r in rows]


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


async def scan_issues(pool: Any, scan_id: str) -> list[dict[str, Any]]:
    """Clusters (priority order) with their proposals (attempt order) and verifications."""
    clusters = await pool.fetch(
        """
        select id::text as id, ref, title, wcag_sc, impact, source_agent, page_count, selectors,
               priority, status, detail
          from public.issue_clusters where scan_id = $1::uuid
         order by priority nulls last, ref
        """,
        scan_id,
    )
    fixes = await pool.fetch(
        """
        select p.cluster_id::text as cluster_id, p.ref, p.attempt, p.patch_type, p.before_html,
               p.after_html, p.css, p.rationale, p.edits, p.wcag_sc,
               v.status as v_status, v.reason as v_reason, v.violations_before,
               v.violations_after, v.new_violations, v.checks, v.warnings, v.evidence
          from public.fix_proposals p
          join public.issue_clusters c on c.id = p.cluster_id
          left join public.verifications v on v.proposal_id = p.id
         where c.scan_id = $1::uuid
         order by p.attempt
        """,
        scan_id,
    )
    by_cluster: dict[str, list[dict[str, Any]]] = {}
    for f in fixes:
        row = _dict(f)
        for key in ("edits", "new_violations", "checks", "warnings", "evidence"):
            row[key] = _json(row[key])
        by_cluster.setdefault(row["cluster_id"], []).append(row)
    out: list[dict[str, Any]] = []
    for c in clusters:
        row = _dict(c)
        row["selectors"] = _json(row["selectors"])
        row["detail"] = _json(row["detail"])
        row["fixes"] = by_cluster.get(row["id"], [])
        out.append(row)
    return out


async def scan_pages(pool: Any, scan_id: str) -> list[dict[str, Any]]:
    rows = await pool.fetch(
        "select url, status from public.pages where scan_id = $1::uuid order by page_index",
        scan_id,
    )
    return [_dict(r) for r in rows]


async def scan_findings(pool: Any, scan_id: str) -> list[dict[str, Any]]:
    rows = await pool.fetch(
        """
        select evidence_id, page_url, source, kind, confidence, wcag_sc, impact, selectors,
               instances
          from public.findings where scan_id = $1::uuid
         order by page_index, evidence_id
        """,
        scan_id,
    )
    out: list[dict[str, Any]] = []
    for r in rows:
        row = _dict(r)
        row["selectors"] = _json(row["selectors"])
        out.append(row)
    return out


async def scan_report(pool: Any, scan_id: str) -> dict[str, Any] | None:
    row = await pool.fetchrow(
        "select body, critic_passes from public.reports where scan_id = $1::uuid", scan_id
    )
    if row is None:
        return None
    return {"body": _json(row["body"]), "critic_passes": row["critic_passes"]}


async def mark_failed(pool: Any, scan_id: str, error: str) -> bool:
    """Fail a queued or running scan. Returns False if it had already finished."""
    status: str = await pool.execute(
        """
        update public.scans set status = 'failed', error = $2, finished_at = now()
         where id = $1::uuid and status in ('queued', 'running')
        """,
        scan_id,
        error,
    )
    return status == "UPDATE 1"
