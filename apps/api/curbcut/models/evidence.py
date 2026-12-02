"""Evidence: deterministic tool findings (and vision judgments) in one shape, with stable IDs.

Agents only ever refer to evidence by ID. WCAG success criteria, confidence, impact, pages and
selectors are always taken from evidence, never from LLM output (CLAUDE.md rule 3).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from curbcut.models.aria import Confidence
from curbcut.models.axe import Impact

EvidenceSource = Literal["axe", "aria", "keyboard", "vision"]

IMPACT_RANK: dict[Impact, int] = {"minor": 1, "moderate": 2, "serious": 3, "critical": 4}
CONFIDENCE_RANK: dict[Confidence, int] = {"best_practice": 1, "candidate": 2, "violation": 3}


class EvidenceItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    """e.g. axe:p0:image-alt, aria:p1:3, kb:p0:0, vis:p2:1 (stable within a scan)."""
    source: EvidenceSource
    page_index: int
    page_url: str
    kind: str
    """axe rule id, or the aria / keyboard / vision issue kind."""
    wcag_sc: list[str]
    """Empty for best-practice findings."""
    confidence: Confidence
    impact: Impact
    selectors: list[str]
    instances: int
    """Number of affected elements (selectors may be truncated)."""
    detail: str
    help_url: str | None = None


class PageEvidence(BaseModel):
    model_config = ConfigDict(frozen=True)

    page_index: int
    url: str
    items: list[EvidenceItem]
    tool_errors: dict[str, str] = {}
    """Tool name -> error message, when a collector failed on this page."""
