"""Element snapshots: what the Fix Author is shown about each element it may patch."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class LabelSource(BaseModel):
    """Visible text right next to a form control: what a label fix should reuse, not repeat."""

    model_config = ConfigDict(frozen=True)

    selector: str
    """Unique selector of the text element (its #id, or a generated path checked to match once)."""
    text: str
    """Its visible text, whitespace collapsed."""
    outer_html: str
    """The whole element, so the Fix Author may turn it into a <label for> with an html edit."""


class StyleRule(BaseModel):
    """A page stylesheet rule that matches the element and sets one of its colour or focus
    styles. A CSS fix may change it: a rule on the element's own selector loses to a more
    specific page rule (fixture 12: `#onetrust-banner-sdk .more` beats `#cookie-more`)."""

    model_config = ConfigDict(frozen=True)

    selector: str
    """The rule's selector, only the parts of a selector list that match the element."""
    declarations: str
    """The colour / outline / shadow declarations it sets, e.g. `color: #b0b0b0`."""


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
    label_sources: list[LabelSource] = []
    """For a form control: visible, non-interactive text elements beside it (at most 2)."""
    styles: dict[str, str] = {}
    """Computed styles relevant to contrast and focus fixes."""
    style_rules: list[StyleRule] = []
    """For each of those styles, the page rule that wins on the element, when it beats a rule on
    `selector` (a CSS fix on `selector` alone would lose to it)."""
    error: str | None = None
    """Set when the selector could not be evaluated (e.g. a shadow-DOM path)."""

    @property
    def patchable(self) -> bool:
        return self.matches == 1 and self.error is None
