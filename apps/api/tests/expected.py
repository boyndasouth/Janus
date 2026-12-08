"""Loader + typed model for fixtures/expected.yaml (moves to evals/ in Milestone 6)."""

from __future__ import annotations

import os
from functools import cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel

Detector = Literal["axe", "keyboard", "aria", "vision", "llm"]
DETERMINISTIC: frozenset[str] = frozenset({"axe", "keyboard", "aria"})


def fixtures_dir() -> Path:
    env = os.environ.get("FIXTURES_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[3] / "fixtures"


class FixExpectation(BaseModel):
    expect: Literal["verified", "needs_human", "not_attempted"]
    """What remediation should end with for this seeded issue."""
    reason: str
    same_as: str | None = None
    """Another seed id: this seed reports the same problem (see janus/evaluation.SeedResult)."""


class ExpectedIssue(BaseModel):
    id: str
    detector: Detector
    rule: str
    selector: str | None = None
    name: str | None = None
    count: int = 1
    review: bool = False
    """axe may report it as needs review (incomplete) instead of a violation."""
    wcag_sc: list[str] = []
    impact: str | None = None
    notes: str | None = None
    fix: FixExpectation | None = None


class MustNotFlag(BaseModel):
    detector: Detector
    rule: str
    selector: str | None = None
    name: str | None = None
    reason: str


class ExpectedPage(BaseModel):
    description: str
    issues: list[ExpectedIssue]
    must_not_flag: list[MustNotFlag] = []
    incidental: list[MustNotFlag] = []
    """Real problems besides the seeded ones (correct findings for precision), with a reason."""


class ExpectedFile(BaseModel):
    version: int
    pages: dict[str, ExpectedPage]


@cache
def load_expected() -> ExpectedFile:
    raw = yaml.safe_load((fixtures_dir() / "expected.yaml").read_text(encoding="utf-8"))
    return ExpectedFile.model_validate(raw)


def cases(detector: str) -> list[tuple[str, ExpectedIssue]]:
    return [
        (page, issue)
        for page, spec in load_expected().pages.items()
        for issue in spec.issues
        if issue.detector == detector
    ]


def negative_cases(detector: str) -> list[tuple[str, MustNotFlag]]:
    return [
        (page, ctrl)
        for page, spec in load_expected().pages.items()
        for ctrl in spec.must_not_flag
        if ctrl.detector == detector
    ]
