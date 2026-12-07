"""Models for the keyboard walk."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from janus.models.aria import Confidence

KeyboardIssueKind = Literal[
    "focus_trap",
    "unreachable_interactive",
    "invisible_focus",
    "positive_tabindex",
    "focus_removed",
]

# Fixed mapping: LLMs never pick the SC for deterministic findings.
KEYBOARD_SC: dict[KeyboardIssueKind, list[str]] = {
    "focus_trap": ["2.1.2"],
    "unreachable_interactive": ["2.1.1"],
    "invisible_focus": ["2.4.7"],
    "positive_tabindex": ["2.4.3"],
    # WCAG failure F55: script removes focus when focus is received.
    "focus_removed": ["2.1.1", "2.4.7", "3.2.1"],
}


class BBox(BaseModel):
    model_config = ConfigDict(frozen=True)

    x: float
    y: float
    width: float
    height: float


class FocusStop(BaseModel):
    model_config = ConfigDict(frozen=True)

    index: int
    selector: str
    tag: str
    role: str | None
    name: str
    bbox: BBox | None
    focus_visible: bool | None
    """None = could not be determined (off-screen, or a script re-focused it after blur)."""
    changed_pixels: int


class KeyboardIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: KeyboardIssueKind
    selectors: list[str]
    wcag_sc: list[str]
    confidence: Confidence
    detail: str


class KeyboardWalkResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    url: str
    max_tabs: int
    stops: list[FocusStop]
    issues: list[KeyboardIssue]
    ended_by: Literal["wrapped", "trap", "cycle_escapable", "max_tabs", "time_limit"]
    """time_limit: stopped after KEYBOARD_WALK_MAX_S (huge pages); the stops so far are kept."""
