"""Models for raw axe-core results."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

Impact = Literal["minor", "moderate", "serious", "critical"]


class AxeNode(BaseModel):
    model_config = ConfigDict(frozen=True)

    target: list[str]
    """CSS selectors; shadow-DOM / iframe paths are joined with ' >>> '."""
    html: str
    failure_summary: str | None = None


class AxeFinding(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule_id: str
    impact: Impact | None
    wcag_sc: list[str]
    """Derived deterministically from axe tags (wcag143 -> 1.4.3). Empty for best-practice rules."""
    tags: list[str]
    best_practice: bool
    help: str
    help_url: str
    nodes: list[AxeNode]


class AxeResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    url: str
    axe_version: str
    violations: list[AxeFinding]
    incomplete: list[AxeFinding]
    """Checks axe could not decide automatically; these need human review."""
    passes_count: int
    inapplicable_count: int
    ran_at: datetime
