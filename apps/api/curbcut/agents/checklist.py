"""The manual-review checklist: what automated testing can't tell you (code only, no LLM)."""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Any, cast

import yaml

from curbcut.models.report import ChecklistItem

_PATH = Path(__file__).resolve().parent / "manual_checklist.yaml"


@cache
def load_checklist() -> list[dict[str, Any]]:
    return cast(list[dict[str, Any]], yaml.safe_load(_PATH.read_text("utf-8")))


def manual_checklist(*, images_found: bool, signals: set[str]) -> list[ChecklistItem]:
    """Every "always" item, plus items whose trigger fired.

    `signals` holds finding kinds and flags such as "wording_review"."""
    out: list[ChecklistItem] = []
    for raw in load_checklist():
        when: str | list[str] = raw.get("when", "always")
        triggered: list[str] = []
        if when == "images":
            if not images_found:
                continue
            triggered = ["images found"]
        elif isinstance(when, list):
            triggered = sorted(signals & set(when))
            if not triggered:
                continue
        out.append(
            ChecklistItem(
                id=raw["id"],
                title=raw["title"],
                why=" ".join(str(raw["why"]).split()),
                wcag_sc=list(raw.get("wcag_sc", [])),
                triggered_by=triggered,
            )
        )
    return out
