"""Scan creation and reads (SPEC §8).

POST order: auth → SSRF validation (the worker validates again before crawling) → page budget
→ re-scan checks, or the 24 h cache (a hit is free) → rate limit → queue depth → insert +
enqueue. Anything after the rate-limit check that fails refunds the request's rate-limit entry.

A re-scan (`rescan_of`) repeats a finished scan of the same URL the caller can read: it skips
the cache (the point is a fresh look) but not the rate limit, and audits the same pages again.
"""

from __future__ import annotations

import logging
import uuid
from typing import Annotated, Any, cast

from fastapi import APIRouter, Query, Request, Response

from janus.compare import FindingRow, PageRow, compare_scans
from janus.core import repo
from janus.core.auth import AuthUser
from janus.core.config import Settings
from janus.core.db import create_scan
from janus.core.errors import ApiError, error_responses, not_found, unavailable
from janus.core.queue import JOB_NAME
from janus.core.ratelimit import (
    RateLimiter,
    RateLimitUnavailableError,
    client_ip,
    ip_key,
    user_key,
)
from janus.core.ssrf import validate_url
from janus.core.storage import StorageError
from janus.models.api import (
    ClusterOut,
    CompareResponse,
    FindingOut,
    IssuesResponse,
    ProposalOut,
    ReportResponse,
    ScanCreate,
    ScanCreated,
    ScanSummary,
    VerificationOut,
)
from janus.models.report import Report
from janus.routes.access import ReadableScan, can_read, summarize
from janus.routes.deps import OptionalUser, PoolDep, ResourcesDep
from janus.tools.crawl import normalize_url

router = APIRouter(prefix="/api/scans", tags=["scans"])
log = logging.getLogger(__name__)


def page_budget(settings: Settings, user: AuthUser | None, requested: int | None) -> int:
    signed_in = user is not None and not user.is_anonymous
    cap = settings.page_budget_auth if signed_in else settings.page_budget_anon
    return min(requested or cap, cap)


def _rate_key(request: Request, settings: Settings, user: AuthUser | None) -> tuple[str, int]:
    if user is not None and not user.is_anonymous:
        return user_key(user.id), settings.rate_limit_user_per_hour
    ip = client_ip(
        request.client.host if request.client else None,
        request.headers.get("x-forwarded-for"),
        settings.trusted_proxy_hops,
    )
    return ip_key(ip, settings.ip_hash_salt), settings.rate_limit_anon_per_hour


@router.post(
    "",
    response_model=ScanCreated,
    status_code=201,
    responses={
        200: {"model": ScanCreated, "description": "A recent scan of the same URL (cached)"},
        **error_responses(401, 422, 429, 503),
    },
)
async def create_scan_route(
    body: ScanCreate,
    request: Request,
    response: Response,
    resources: ResourcesDep,
    pool: PoolDep,
    user: OptionalUser,
) -> ScanCreated:
    settings = resources.settings
    validated = await validate_url(body.url.strip(), settings=settings, resolver=resources.resolver)
    user_id = user.id if user is not None and not user.is_anonymous else None
    earlier = await _rescan_target(pool, body, user, validated.url)
    pages = page_budget(settings, user, body.pages or (earlier["page_budget"] if earlier else None))

    cached = (
        None
        if earlier is not None
        else await repo.find_cached_scan(
            pool,
            normalized_url=validated.url,
            hours=settings.scan_cache_hours,
            min_pages=pages,
            user_id=user_id,
        )
    )
    if cached is not None:
        response.status_code = 200
        summary = await summarize(pool, cached, settings)
        return ScanCreated(
            scan_id=cached["id"],
            share_slug=cached["share_slug"],
            status=cached["status"],
            page_budget=cached["page_budget"],
            cached=True,
            queue_position=summary.queue_position,
            estimated_start_seconds=summary.estimated_start_seconds,
        )

    if resources.redis is None:
        raise unavailable("queue_unavailable", "Scans cannot be started right now.")
    limiter = RateLimiter(resources.redis)
    key, limit = _rate_key(request, settings, user)
    try:
        decision, ticket = await limiter.hit(key, limit)
    except RateLimitUnavailableError as exc:
        raise unavailable("queue_unavailable", "Scans cannot be started right now.") from exc
    if not decision.allowed or ticket is None:
        who = "per account" if user_id else "per visitor"
        raise ApiError(
            429,
            "rate_limited",
            f"Limit of {limit} new scans per hour {who} reached. Try again later.",
            headers={"Retry-After": str(decision.retry_after_s)},
        )

    scan_id = str(uuid.uuid4())
    try:
        snapshot = await repo.queue_snapshot(pool)
        if snapshot.queued >= settings.max_queue_depth:
            raise ApiError(
                503,
                "queue_full",
                "Too many scans are waiting. Try again in a few minutes.",
                headers={"Retry-After": "120"},
            )
        slug = await create_scan(
            pool,
            scan_id=scan_id,
            start_url=validated.url,
            normalized_url=validated.url,
            page_budget=pages,
            user_id=user_id,
            status="queued",
            rescan_of=earlier["id"] if earlier else None,
        )
    except BaseException:
        await limiter.refund(ticket)
        raise
    try:
        await resources.redis.enqueue_job(JOB_NAME, scan_id, _job_id=scan_id)
    except Exception as exc:  # noqa: BLE001 - any Redis failure: the scan never ran
        log.error("enqueue failed for %s: %s", scan_id, type(exc).__name__)
        await repo.mark_failed(pool, scan_id, "The scan could not be queued.")
        await limiter.refund(ticket)
        raise unavailable("queue_unavailable", "Scans cannot be started right now.") from exc

    row = await repo.get_scan(pool, scan_id)
    summary = await summarize(pool, row or {}, settings) if row else None
    return ScanCreated(
        scan_id=scan_id,
        share_slug=slug,
        status="queued",
        page_budget=pages,
        cached=False,
        queue_position=summary.queue_position if summary else None,
        estimated_start_seconds=summary.estimated_start_seconds if summary else None,
    )


FINISHED = ("completed", "partial")


async def _rescan_target(
    pool: Any, body: ScanCreate, user: AuthUser | None, url: str
) -> dict[str, Any] | None:
    """The scan a re-scan repeats: readable by the caller, finished, and of the same URL."""
    if body.rescan_of is None:
        return None
    row = await repo.get_scan(pool, str(body.rescan_of))
    if row is None or not can_read(row, user, body.rescan_slug):
        raise not_found("Scan to repeat")
    if row["status"] not in FINISHED:
        raise ApiError(422, "rescan_not_finished", "Only a finished scan can be scanned again.")
    if row["normalized_url"] != url:
        raise ApiError(
            422, "rescan_different_site", "A re-scan must use the same URL as the scan it repeats."
        )
    return row


@router.get("/{scan_id}", response_model=ScanSummary, responses=error_responses(401, 404, 422, 503))
async def get_scan_route(scan: ReadableScan, pool: PoolDep, resources: ResourcesDep) -> ScanSummary:
    return await summarize(pool, scan, resources.settings)


@router.get(
    "/{scan_id}/issues",
    response_model=IssuesResponse,
    responses=error_responses(401, 404, 422, 503),
)
async def get_issues_route(
    scan: ReadableScan, pool: PoolDep, resources: ResourcesDep
) -> IssuesResponse:
    rows = await repo.scan_issues(pool, scan["id"])
    signed = await _sign_evidence(resources, rows)
    return IssuesResponse(clusters=[_cluster(row, signed) for row in rows])


async def _sign_evidence(resources: Any, rows: list[dict[str, Any]]) -> dict[str, str | None]:
    paths: set[str] = set()
    for row in rows:
        for fix in row["fixes"]:
            paths.update(_evidence(fix))
    if not paths or resources.storage is None:
        return {}
    try:
        return await resources.storage.sign(
            sorted(paths), resources.settings.evidence_signed_url_ttl_s
        )
    except StorageError as exc:  # screenshots are optional: the issues still load
        log.warning("evidence signing failed: %s", exc)
        return {}


def _evidence(fix: dict[str, Any]) -> list[str]:
    return [str(p) for p in cast(list[Any], fix["evidence"] or [])]


def _cluster(row: dict[str, Any], signed: dict[str, str | None]) -> ClusterOut:
    detail: dict[str, Any] = row["detail"] or {}
    cluster: dict[str, Any] = detail.get("cluster", {})
    remediation: dict[str, Any] = detail.get("remediation", {})
    return ClusterOut(
        id=row["ref"],
        title=row["title"],
        root_cause=cluster.get("root_cause"),
        wcag_sc=list(row["wcag_sc"] or []),
        impact=row["impact"],
        source_agents=row["source_agent"],
        page_count=row["page_count"],
        pages=list(cluster.get("pages", [])),
        selectors=list(row["selectors"] or []),
        priority=row["priority"],
        status=row["status"],
        status_reason=remediation.get("reason"),
        findings=[FindingOut.model_validate(f) for f in remediation.get("findings", [])],
        proposals=[_proposal(fix, signed) for fix in row["fixes"]],
    )


def _proposal(fix: dict[str, Any], signed: dict[str, str | None]) -> ProposalOut:
    verification = None
    if fix["v_status"] is not None:
        urls = [signed.get(p) for p in _evidence(fix)]
        verification = VerificationOut(
            status=fix["v_status"],
            reason=fix["v_reason"],
            violations_before=fix["violations_before"],
            violations_after=fix["violations_after"],
            new_violations=fix["new_violations"] or [],
            checks=fix["checks"] or [],
            warnings=fix["warnings"] or [],
            evidence_urls=[u for u in urls if u],
        )
    return ProposalOut(
        id=fix["ref"],
        attempt=fix["attempt"],
        patch_type=fix["patch_type"],
        before_html=fix["before_html"],
        after_html=fix["after_html"],
        css=fix["css"],
        rationale=fix["rationale"],
        edits=fix["edits"] or [],
        wcag_sc=list(fix["wcag_sc"] or []),
        verification=verification,
    )


@router.get(
    "/{scan_id}/report",
    response_model=ReportResponse,
    responses=error_responses(401, 404, 422, 503),
)
async def get_report_route(scan: ReadableScan, pool: PoolDep) -> ReportResponse:
    row = await repo.scan_report(pool, scan["id"])
    if row is None:
        raise ApiError(404, "report_not_ready", "The report is not ready yet.")
    return ReportResponse(
        report=Report.model_validate(row["body"]), critic_passes=row["critic_passes"]
    )


@router.get(
    "/{scan_id}/compare",
    response_model=CompareResponse,
    responses=error_responses(401, 404, 422, 503),
)
async def compare_route(
    scan: ReadableScan,
    pool: PoolDep,
    resources: ResourcesDep,
    user: OptionalUser,
    other: Annotated[uuid.UUID, Query(alias="with", description="The scan to compare with")],
    with_slug: Annotated[
        str | None, Query(max_length=64, description="Share slug of the other scan")
    ] = None,
) -> CompareResponse:
    """Compare two finished scans of the same site (in either order: the older is `earlier`).
    Matching is by code, with no AI calls."""
    row = await repo.get_scan(pool, str(other))
    if row is None or not can_read(row, user, with_slug):
        raise not_found("Scan to compare with")
    if row["id"] == scan["id"]:
        raise ApiError(422, "compare_same_scan", "Choose a different scan to compare with.")
    if row["normalized_url"] != scan["normalized_url"]:
        raise ApiError(422, "compare_different_site", "Only scans of the same URL can be compared.")
    if row["status"] not in FINISHED or scan["status"] not in FINISHED:
        raise ApiError(422, "scan_not_finished", "Both scans must be finished to compare them.")
    if not (row["findings_recorded"] and scan["findings_recorded"]):
        raise ApiError(
            422,
            "scan_predates_comparison",
            "One of these scans was made before findings were stored for comparison. "
            "Scan the site again to compare.",
        )
    earlier, later = sorted([scan, row], key=lambda r: r["created_at"])

    async def load(s: dict[str, Any]) -> tuple[list[PageRow], list[FindingRow]]:
        pages = [
            PageRow(url=normalize_url(p["url"]) or p["url"], status=p["status"])
            for p in await repo.scan_pages(pool, s["id"])
        ]
        findings = [
            FindingRow(
                evidence_id=f["evidence_id"],
                page_url=f["page_url"],
                source=f["source"],
                kind=f["kind"],
                confidence=f["confidence"],
                wcag_sc=list(f["wcag_sc"] or []),
                impact=f["impact"],
                selectors=[str(x) for x in cast(list[Any], f["selectors"] or [])],
                instances=f["instances"],
            )
            for f in await repo.scan_findings(pool, s["id"])
        ]
        return pages, findings

    pages_a, findings_a = await load(earlier)
    pages_b, findings_b = await load(later)
    result = compare_scans(pages_a, pages_b, findings_a, findings_b)
    settings = resources.settings
    return CompareResponse(
        earlier=await summarize(pool, earlier, settings),
        later=await summarize(pool, later, settings),
        pages_compared=result.pages_compared,
        pages_not_compared=result.pages_not_compared,
        checked=result.checked,
        may_differ=result.may_differ,
    )
