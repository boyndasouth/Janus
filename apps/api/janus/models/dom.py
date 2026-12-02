"""Element snapshots: what the Fix Author is shown about each element it may patch."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class ElementSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    page_index: int
    selector: str
    matches: int
    """How many elements the selector matched (a patch needs exactly 1)."""
    outer_html: str = ""
    """The element's outerHTML, or only its opening tag when `complete` is False."""
    complete: bool = False
    """True when `outer_html` is the whole element. Only complete elements may be replaced by
    an html edit; otherwise the model could drop content it never saw."""
    parent_tag: str = ""
    """The parent's opening tag (context for wrapping fixes)."""
    context_text: str = ""
    """Visible text of the parent, clipped (grounding for label / link wording)."""
    styles: dict[str, str] = {}
    """Computed styles relevant to contrast and focus fixes."""
    error: str | None = None
    """Set when the selector could not be evaluated (e.g. a shadow-DOM path)."""

    @property
    def patchable(self) -> bool:
        return self.matches == 1 and self.error is None
