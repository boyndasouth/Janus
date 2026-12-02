"""Agent outputs (SPEC §6). Validators reject anything an LLM could invent.

Each model that an LLM produces is validated with a `context` dict (passed through
`RoutedLLM.complete(context=...)`), so references are checked against the real evidence:

- CrawlPlan: {"candidates": set[str], "required": list[str], "page_budget": int}
- SpecialistReview: {"evidence_ids": set[str], "judgment_kinds": set[str], "source_text": str,
                     "selectors": set[str]}
- VisionReview: {"selectors": set[str]}
- AuditorOutput: {"evidence_ids": set[str]}
- TriageDraft: {"cluster_ids": set[str]}

Computed models (IssueCluster, TriagedIssue) are built by code in `curbcut/agents/clustering.py`.
"""

from __future__ import annotations

from typing import Any, Literal, cast

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

from curbcut.models.aria import Confidence
from curbcut.models.axe import Impact
from curbcut.models.evidence import EvidenceSource


def _ctx(info: ValidationInfo) -> dict[str, Any]:
    return info.context or {}


def _clean_id(value: object) -> object:
    """Models often copy an id with the digest's brackets ("[axe:p0:x]"); accept the id."""
    return value.strip().strip("[]").strip() if isinstance(value, str) else value


def _clean_ids(value: object) -> object:
    if isinstance(value, list):
        return [_clean_id(v) for v in cast(list[object], value)]
    return value


# ---- Crew A: Crawl Planner -------------------------------------------------------------


class PageTarget(BaseModel):
    url: str
    reason: str = Field(max_length=300)
    template_guess: str = Field(max_length=120)


class CrawlPlan(BaseModel):
    pages: list[PageTarget] = Field(min_length=1)

    @model_validator(mode="after")
    def _only_known_urls(self, info: ValidationInfo) -> CrawlPlan:
        ctx = _ctx(info)
        urls = [p.url for p in self.pages]
        if len(set(urls)) != len(urls):
            raise ValueError("pages must not repeat a URL")
        candidates: set[str] | None = ctx.get("candidates")
        if candidates is not None:
            unknown = [u for u in urls if u not in candidates]
            if unknown:
                raise ValueError(f"URLs must come from the candidate list; not found: {unknown}")
        budget: int | None = ctx.get("page_budget")
        if budget is not None and len(urls) > budget:
            raise ValueError(f"at most {budget} pages allowed, got {len(urls)}")
        missing = [u for u in ctx.get("required", []) if u not in urls]
        if missing:
            raise ValueError(f"these pages must be included: {missing}")
        return self


# ---- Crew B: specialists ---------------------------------------------------------------

JudgmentKind = Literal[
    # Screen Reader Simulator
    "placeholder_as_label",
    "ambiguous_link_text",
    "aria_misuse",
    "heading_not_descriptive",
    # Keyboard Navigator
    "illogical_focus_order",
]

# Fixed mapping: an LLM picks the kind; the success criterion is looked up, never generated.
JUDGMENT_SC: dict[JudgmentKind, list[str]] = {
    "placeholder_as_label": ["3.3.2"],
    "ambiguous_link_text": ["2.4.4"],
    "aria_misuse": ["4.1.2"],
    "heading_not_descriptive": ["2.4.6"],
    "illogical_focus_order": ["2.4.3"],
}
SCREEN_READER_KINDS: frozenset[str] = frozenset(
    {"placeholder_as_label", "ambiguous_link_text", "aria_misuse", "heading_not_descriptive"}
)
KEYBOARD_KINDS: frozenset[str] = frozenset({"illogical_focus_order"})


class SpecialistFinding(BaseModel):
    """A specialist's reading of one or more deterministic evidence items."""

    evidence_ids: list[str] = Field(min_length=1)
    title: str = Field(max_length=120)
    user_impact: str = Field(max_length=400)
    """Plain language: what a person using a keyboard / screen reader experiences."""

    _ids = field_validator("evidence_ids", mode="before")(_clean_ids)
    severity: Impact
    false_positive: bool = False
    """True when the specialist judges a *candidate* item to be fine in context."""


class JudgmentFinding(BaseModel):
    """An issue only judgment can find (no deterministic evidence item)."""

    kind: JudgmentKind
    quote: str = Field(min_length=1, max_length=300)
    """Exact text copied from the snapshot / focus order this judgment is about."""
    selectors: list[str] = []
    title: str = Field(max_length=120)
    user_impact: str = Field(max_length=400)
    severity: Impact


class SpecialistReview(BaseModel):
    findings: list[SpecialistFinding] = []
    judgments: list[JudgmentFinding] = []

    @model_validator(mode="after")
    def _grounded(self, info: ValidationInfo) -> SpecialistReview:
        ctx = _ctx(info)
        known: set[str] | None = ctx.get("evidence_ids")
        if known is not None:
            unknown = sorted({e for f in self.findings for e in f.evidence_ids} - known)
            if unknown:
                raise ValueError(f"unknown evidence_ids: {unknown}")
        kinds: set[str] | None = ctx.get("judgment_kinds")
        if kinds is not None:
            bad = sorted({j.kind for j in self.judgments} - kinds)
            if bad:
                raise ValueError(f"judgment kinds not allowed for this agent: {bad}")
        source: str | None = ctx.get("source_text")
        if source is not None:
            flat = " ".join(source.split()).lower()
            ungrounded = [
                j.quote for j in self.judgments if " ".join(j.quote.split()).lower() not in flat
            ]
            if ungrounded:
                raise ValueError(f"quotes must be copied exactly from the input: {ungrounded}")
        selectors: set[str] | None = ctx.get("selectors")
        if selectors is not None:
            unknown_sel = sorted({s for j in self.judgments for s in j.selectors} - selectors)
            if unknown_sel:
                raise ValueError(f"selectors must come from the input list: {unknown_sel}")
        return self


ImageVerdict = Literal[
    "ok",
    "decorative_ok",
    "missing",
    "not_descriptive",
    "inaccurate",
    "should_be_decorative",
    "decorative_but_meaningful",
    "image_of_text",
]

# verdict -> (evidence kind, WCAG SC). "ok" and "decorative_ok" produce no evidence.
VISION_VERDICTS: dict[str, tuple[str, list[str]]] = {
    "missing": ("alt_missing", ["1.1.1"]),
    "not_descriptive": ("alt_not_descriptive", ["1.1.1"]),
    "inaccurate": ("alt_inaccurate", ["1.1.1"]),
    "should_be_decorative": ("alt_should_be_empty", ["1.1.1"]),
    "decorative_but_meaningful": ("decorative_but_meaningful", ["1.1.1"]),
    "image_of_text": ("image_of_text", ["1.4.5"]),
}


class ImageJudgment(BaseModel):
    selector: str
    verdict: ImageVerdict
    description: str = Field(max_length=300)
    """What the image actually shows (from looking at it)."""
    suggested_alt: str | None = Field(default=None, max_length=250)
    """Only from an image the model has seen; "" for decorative."""
    rationale: str = Field(max_length=300)


class VisionReview(BaseModel):
    images: list[ImageJudgment] = []

    @model_validator(mode="after")
    def _known_images(self, info: ValidationInfo) -> VisionReview:
        selectors: set[str] | None = _ctx(info).get("selectors")
        if selectors is not None:
            unknown = sorted({i.selector for i in self.images} - selectors)
            if unknown:
                raise ValueError(f"judge only the images provided; unknown selectors: {unknown}")
        return self


# ---- Auditor: clusters -----------------------------------------------------------------


class ClusterDraft(BaseModel):
    title: str = Field(max_length=120)
    root_cause: str = Field(max_length=400)
    evidence_ids: list[str] = Field(min_length=1)

    _ids = field_validator("evidence_ids", mode="before")(_clean_ids)


class AuditorOutput(BaseModel):
    clusters: list[ClusterDraft] = []

    @model_validator(mode="after")
    def _partition(self, info: ValidationInfo) -> AuditorOutput:
        known: set[str] | None = _ctx(info).get("evidence_ids")
        seen: set[str] = set()
        for cluster in self.clusters:
            for eid in cluster.evidence_ids:
                if known is not None and eid not in known:
                    raise ValueError(f"unknown evidence_id: {eid}")
                if eid in seen:
                    raise ValueError(f"evidence_id {eid} is in more than one cluster")
                seen.add(eid)
        return self


class IssueCluster(BaseModel):
    """Computed from a ClusterDraft (or the deterministic baseline) plus its evidence."""

    model_config = ConfigDict(frozen=True)

    id: str
    title: str
    root_cause: str
    evidence_ids: list[str]
    source_agents: list[EvidenceSource]
    wcag_sc: list[str]
    impact: Impact
    confidence: Confidence
    pages: list[str]
    page_count: int
    selectors: list[str]
    origin: Literal["auditor", "baseline"]


# ---- Triage Lead -----------------------------------------------------------------------

FixEffort = Literal["low", "medium", "high"]


class TriageItem(BaseModel):
    cluster_id: str
    _id = field_validator("cluster_id", mode="before")(_clean_id)
    user_impact: int = Field(ge=1, le=5)
    """1 = cosmetic, 5 = blocks a task for some users."""
    fix_effort: FixEffort
    rationale: str = Field(max_length=400)


class Merge(BaseModel):
    cluster_id: str
    into: str
    _ids = field_validator("cluster_id", "into", mode="before")(_clean_id)
    reason: str = Field(max_length=200)


class TriageDraft(BaseModel):
    issues: list[TriageItem] = []
    merges: list[Merge] = []

    @model_validator(mode="after")
    def _known_clusters(self, info: ValidationInfo) -> TriageDraft:
        known: set[str] | None = _ctx(info).get("cluster_ids")
        if known is None:
            return self
        ids = [i.cluster_id for i in self.issues]
        refs = ids + [m.cluster_id for m in self.merges] + [m.into for m in self.merges]
        unknown = sorted(set(refs) - known)
        if unknown:
            raise ValueError(f"unknown cluster ids: {unknown}")
        if len(set(ids)) != len(ids):
            raise ValueError("rate each cluster at most once")
        merged = {m.cluster_id for m in self.merges}
        if any(m.cluster_id == m.into for m in self.merges):
            raise ValueError("a cluster cannot merge into itself")
        if merged & {m.into for m in self.merges}:
            raise ValueError("merge targets must not themselves be merged")
        return self


class TriagedIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    cluster_id: str
    priority: int
    """1 = fix first."""
    user_impact: int
    reach: int
    """Pages affected (computed)."""
    fix_effort: FixEffort
    score: float
    """Computed: user_impact x reach factor x effort factor x confidence factor."""
    rationale: str
    selected: bool
    """Chosen for remediation (top TRIAGE_TOP_N by score)."""
    merged_cluster_ids: list[str] = []
    origin: Literal["triage_lead", "baseline"]
