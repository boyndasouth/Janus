"""ScanFlow state (SPEC §6). Every field has a default: CrewAI creates the state, then the flow
fills it in step by step."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from janus.llm.ledger import LedgerSnapshot
from janus.models.agents import CrawlPlan, ImageJudgment, IssueCluster, TriagedIssue
from janus.models.crawl import CrawlResult
from janus.models.dom import ElementSnapshot
from janus.models.evidence import EvidenceItem
from janus.models.remediation import FinalAudit, RemediationItem
from janus.models.report import Report


class PageResult(BaseModel):
    page_index: int
    url: str
    template_guess: str = ""
    status: Literal["audited", "not_audited"] = "audited"
    not_audited_reason: str | None = None
    """Why nothing was checked on this page (it never loaded, or the time budget ran out)."""
    evidence: list[EvidenceItem] = []
    """After specialist dismissals; includes vision and judgment evidence."""
    dismissed: list[str] = []
    """Candidate evidence ids a specialist judged fine in context (kept for the report)."""
    tool_errors: dict[str, str] = {}
    agents_run: list[str] = []
    agents_failed: list[str] = []
    images_found: int = 0
    images_reviewed: int = 0
    image_judgments: list[ImageJudgment] = []
    """The Vision Inspector's verdicts (the only source of alt text a fix may use)."""
    notes: list[str] = []
    """Specialists' plain-language findings, passed to the Triage Lead."""
    consent_banner: str | None = None
    """Consent platform whose banner was hidden for the keyboard walk and screenshots
    (tools/consent.py); axe and the accessibility tree still audited it."""


class ScanState(BaseModel):
    scan_id: str = ""
    start_url: str = ""
    page_budget: int = 2

    crawl: CrawlResult | None = None
    crawl_plan: CrawlPlan | None = None
    plan_origin: Literal["crawl_planner", "deterministic", "previous_scan"] | None = None
    revisit: list[str] = []
    """A re-scan: the pages the earlier scan audited, audited again (those the crawl still
    finds and allows), so the two scans can be compared page by page."""

    pages: list[PageResult] = []
    skipped_pages: list[str] = []
    """Planned pages not audited because the wall-clock budget ran out (also marked
    not_audited on the page)."""
    clusters: list[IssueCluster] = []
    triaged: list[TriagedIssue] = []

    fix_enabled: bool = True
    element_snapshots: list[ElementSnapshot] = []
    """What the Fix Author was shown about each target element."""
    remediation: dict[str, RemediationItem] = {}
    """Selected clusters (by id) and what happened to their fixes."""
    fix_rounds: int = 0
    remediation_stopped: str | None = None
    """Set when a budget stopped remediation before every selected issue was settled."""
    final_audit: FinalAudit | None = None
    score_before: int | None = None
    score_after: int | None = None
    report: Report | None = None
    critic_passes: int = 0

    tokens_used: int = 0
    usage: LedgerSnapshot | None = None
    ai_unavailable: bool = False
    ai_unavailable_reason: str | None = None
    providers_exhausted: dict[str, str] = {}
    """provider -> 'until <reset> (<model>): <message>' for providers that hit a daily quota
    during the scan; calls continued on the remaining models."""
    quota_exhausted: dict[str, str] = {}
    """Set only when every model of a chain (text or vision) was exhausted and LLM use stopped
    (CLI exit 3): provider -> same description."""
    partial_reason: str | None = None
    """Set when a budget stopped the scan early: results are partial."""
    agent_failures: list[str] = []
    """'agent: reason' for agents whose output failed validation twice."""
