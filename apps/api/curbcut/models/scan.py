"""ScanFlow state (SPEC §6). Every field has a default: CrewAI creates the state, then the flow
fills it in step by step."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from curbcut.llm.ledger import LedgerSnapshot
from curbcut.models.agents import CrawlPlan, IssueCluster, TriagedIssue
from curbcut.models.crawl import CrawlResult
from curbcut.models.evidence import EvidenceItem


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
    notes: list[str] = []
    """Specialists' plain-language findings, passed to the Triage Lead."""


class ScanState(BaseModel):
    scan_id: str = ""
    start_url: str = ""
    page_budget: int = 2

    crawl: CrawlResult | None = None
    crawl_plan: CrawlPlan | None = None
    plan_origin: Literal["crawl_planner", "deterministic"] | None = None

    pages: list[PageResult] = []
    skipped_pages: list[str] = []
    """Planned pages not audited because the wall-clock budget ran out (also marked
    not_audited on the page)."""
    clusters: list[IssueCluster] = []
    triaged: list[TriagedIssue] = []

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
