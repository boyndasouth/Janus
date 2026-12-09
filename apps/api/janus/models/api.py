"""Request/response schemas of the HTTP API (SPEC §8). The frontend's TypeScript types are
generated from the OpenAPI schema these produce (apps/api/openapi.json)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from janus.models.axe import Impact
from janus.models.compare import ComparedPage, FindingChanges
from janus.models.remediation import (
    CheckResult,
    FindingStatus,
    NewViolation,
    PatchEdit,
    PatchType,
    VerifyStatus,
)
from janus.models.report import Report


class ErrorDetail(BaseModel):
    code: str = Field(examples=["rate_limited"])
    message: str


class ErrorBody(BaseModel):
    """Every error response: `{error: {code, message}}`."""

    error: ErrorDetail


ComponentStatus = Literal["ok", "down", "not_configured"]


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    db: ComponentStatus
    redis: ComponentStatus


# ---- scans ---------------------------------------------------------------------------------

ScanStatus = Literal["queued", "running", "completed", "failed", "partial"]


class ScanCreate(BaseModel):
    url: str = Field(min_length=1, max_length=2048, examples=["https://example.gov/"])
    pages: int | None = Field(
        default=None,
        ge=1,
        le=50,
        description="Pages to audit; capped at 5 anonymous / 15 signed in.",
    )
    rescan_of: uuid.UUID | None = Field(
        default=None,
        description="Re-scan: the finished scan of the same URL to repeat. Its pages are audited "
        "again (those the crawl still finds) and the 24 h cache is skipped.",
    )
    rescan_slug: str | None = Field(
        default=None,
        max_length=64,
        description="Share slug of `rescan_of`, when the caller does not own it.",
    )


class ScanCreated(BaseModel):
    scan_id: str
    share_slug: str
    """Anyone with the slug can read this scan (pass it as ?slug= or X-Share-Slug)."""
    status: ScanStatus
    page_budget: int
    cached: bool
    """True when a scan of the same URL from the last 24 h was returned instead of a new one."""
    queue_position: int | None = None
    """1 = next to start; null once running or finished."""
    estimated_start_seconds: int | None = None
    """Rough wait before a queued scan starts; null once running or finished."""


class ScanSummary(BaseModel):
    id: str
    start_url: str
    status: ScanStatus
    page_budget: int
    score_before: int | None
    score_after: int | None
    tokens_used: int
    error: str | None
    is_example: bool
    share_slug: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    queue_position: int | None = None
    estimated_start_seconds: int | None = None
    rescan_of: str | None = None
    """The scan this one repeats (a re-scan), if any."""
    comparable: bool = False
    """Its findings were stored, so it can be compared with another scan of the same site."""


class ScanPage(BaseModel):
    items: list[ScanSummary]
    next_before: datetime | None
    """Pass as `before` to get the next page; null on the last page."""


class QueueStatus(BaseModel):
    queued: int
    running: int
    max_concurrent: int
    poll_delay_s: float


# ---- issues, fixes, report -------------------------------------------------------------------


class VerificationOut(BaseModel):
    status: VerifyStatus
    reason: str | None
    violations_before: int
    violations_after: int
    new_violations: list[NewViolation]
    checks: list[CheckResult]
    warnings: list[str]
    evidence_urls: list[str]
    """Signed before/after screenshot URLs (expire after EVIDENCE_SIGNED_URL_TTL_S)."""


class ProposalOut(BaseModel):
    id: str
    attempt: int
    patch_type: PatchType
    before_html: str | None
    after_html: str | None
    css: str | None
    rationale: str | None
    edits: list[PatchEdit]
    wcag_sc: list[str]
    verification: VerificationOut | None


class FindingOut(BaseModel):
    """What happened to one finding of an issue."""

    evidence_id: str
    kind: str
    page_index: int
    status: FindingStatus
    reason: str


class ClusterOut(BaseModel):
    id: str
    title: str
    root_cause: str | None
    wcag_sc: list[str]
    """Empty for best-practice findings: no success criterion is ever invented."""
    impact: Impact | None
    source_agents: str
    page_count: int
    pages: list[str]
    selectors: list[str]
    priority: int | None
    status: Literal["open", "fixed_verified", "partly_fixed", "needs_human", "not_attempted"]
    status_reason: str | None
    findings: list[FindingOut] = []
    """Per finding, once the issue was selected for fixing (empty for older scans)."""
    proposals: list[ProposalOut]


class IssuesResponse(BaseModel):
    clusters: list[ClusterOut]


class ReportResponse(BaseModel):
    report: Report
    critic_passes: int


# ---- re-scan comparison ----------------------------------------------------------------------


class CompareResponse(BaseModel):
    """What changed between two finished scans of the same site, matched by page, rule and
    element. A finding missing from the later scan is "no longer detected": the site changed.
    Janus's own fixes are proposals and are never assumed to be applied."""

    earlier: ScanSummary
    later: ScanSummary
    pages_compared: list[str]
    pages_not_compared: list[ComparedPage]
    """Pages audited in only one of the scans (or in neither): their findings are left out."""
    checked: FindingChanges
    """Findings of the deterministic checks (axe, keyboard walk, accessibility tree)."""
    may_differ: FindingChanges
    """Vision, specialist-judgment and candidate findings: they can differ between two runs of
    an unchanged page, so they are not in `checked`."""
