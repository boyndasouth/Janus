"""Models for the accessibility-tree snapshot and its deterministic structural checks."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

AriaIssueKind = Literal[
    "skipped_heading_level",
    "missing_h1",
    "multiple_h1",
    "no_main_landmark",
    "duplicate_landmark_unlabeled",
    "unnamed_button",
    "unnamed_link",
    "unnamed_form_control",
    "generic_link_text",
    "placeholder_as_label",
]

Confidence = Literal["violation", "candidate", "best_practice"]
"""violation: fails the SC as detected. candidate: may fail; needs context/judgment.
best_practice: not a WCAG failure on its own (wcag_sc is empty)."""


class AriaNode(BaseModel):
    model_config = ConfigDict(frozen=True)

    role: str
    name: str | None = None
    attrs: dict[str, str] = {}
    """Bracketed state, e.g. {'level': '1', 'selected': ''}."""
    props: dict[str, str] = {}
    """Slash properties, e.g. {'url': '#home'}."""
    text: str | None = None
    """Inline text content (e.g. `button "Help": "?"`)."""
    children: list[AriaNode] = []


class Heading(BaseModel):
    model_config = ConfigDict(frozen=True)

    level: int
    name: str


class Landmark(BaseModel):
    model_config = ConfigDict(frozen=True)

    role: str
    name: str | None


class AriaIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: AriaIssueKind
    name: str | None
    selector: str | None = None
    """Set by DOM-level checks (e.g. placeholder_as_label); snapshot checks have no node."""
    detail: str
    wcag_sc: list[str]
    confidence: Confidence


class AriaSnapshotResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    url: str
    raw: str
    tree: list[AriaNode]
    headings: list[Heading]
    landmarks: list[Landmark]
    issues: list[AriaIssue]
