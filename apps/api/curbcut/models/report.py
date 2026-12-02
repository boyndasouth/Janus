"""Report models (SPEC §6, Crew D)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class ChecklistItem(BaseModel):
    """One "what automated testing can't tell you" item (static, code-written)."""

    model_config = ConfigDict(frozen=True)

    id: str
    title: str
    why: str
    wcag_sc: list[str] = []
    triggered_by: list[str] = []
    """Why a conditional item was included (empty for items that are always included)."""
