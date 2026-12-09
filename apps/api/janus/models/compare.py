"""Re-scan comparison (janus/compare.py): what changed between two scans of the same site."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from janus.models.axe import Impact

PageState = Literal["audited", "not_audited", "absent"]
"""absent: the page was not part of that scan."""


class ComparedFinding(BaseModel):
    """One rule on one page, and the elements in one category (no longer detected, new, or
    still detected)."""

    page_url: str
    source: str
    """axe, keyboard, aria or vision"""
    kind: str
    """axe rule id, or the keyboard / aria / vision kind"""
    wcag_sc: list[str]
    """Empty for best-practice findings: no success criterion is ever invented."""
    impact: Impact | None
    selectors: list[str]
    """The elements in this category, as far as both scans listed them."""
    instances: int
    """How many elements are in this category."""
    count_only: bool
    """True when a scan listed only some of the elements (or none, e.g. a missing landmark):
    the elements are then compared by count, and `selectors` may be incomplete."""


class ChangeCounts(BaseModel):
    no_longer_detected: int = 0
    new: int = 0
    still_detected: int = 0


class FindingChanges(BaseModel):
    counts: ChangeCounts = Field(default_factory=ChangeCounts)
    no_longer_detected: list[ComparedFinding] = []
    """Detected in the earlier scan, not in the later one: the site changed. Never "fixed":
    Janus's fixes are proposals, not changes to the site."""
    new: list[ComparedFinding] = []
    still_detected: list[ComparedFinding] = []


class ComparedPage(BaseModel):
    """A page that was not audited in both scans, so it is not compared."""

    url: str
    earlier: PageState
    later: PageState
