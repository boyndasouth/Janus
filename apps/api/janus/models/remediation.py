"""Remediation (SPEC §6, Crew C): Fix Author output, proposals, verifications, per-issue state.

The Fix Author writes only `FixAuthorOutput` (validated in `janus/agents/fix_rules.py` with a
`context` built by `janus/agents/fixability.py`). Everything else here is built by code: the
WCAG SC, the before-HTML, the applied after-HTML and every verification number.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    ValidationInfo,
    field_validator,
    model_validator,
)

from janus.models.agents import _clean_id  # pyright: ignore[reportPrivateUsage]
from janus.models.evidence import EvidenceItem

PatchType = Literal["html", "css", "attr"]


# ---- Fix Author output (LLM) -----------------------------------------------------------


class HtmlEdit(BaseModel):
    """Replace one element (its outerHTML) with `after_html`: exactly one element."""

    page_index: int
    selector: str
    after_html: str = Field(min_length=1, max_length=4_000)


class AttrEdit(BaseModel):
    """Set and/or remove attributes on one element."""

    page_index: int
    selector: str
    set: dict[str, str] = {}
    remove: list[str] = []


class FixDraft(BaseModel):
    cluster_id: str
    _id = field_validator("cluster_id", mode="before")(_clean_id)
    patch_type: PatchType
    html_edits: list[HtmlEdit] = []
    attr_edits: list[AttrEdit] = []
    css: str | None = None
    rationale: str = Field(max_length=500)


class CannotFix(BaseModel):
    cluster_id: str
    _id = field_validator("cluster_id", mode="before")(_clean_id)
    reason: str = Field(max_length=300)


class FixAuthorOutput(BaseModel):
    fixes: list[FixDraft] = []
    cannot_fix: list[CannotFix] = []
    _invalid: dict[str, str] = PrivateAttr(default_factory=dict[str, str])

    @property
    def invalid(self) -> dict[str, str]:
        """cluster id -> validation errors of a draft that broke the rules. Such drafts are
        removed from `fixes`, so one bad fix does not sink the rest of the batch."""
        return self._invalid

    @model_validator(mode="after")
    def _rules(self, info: ValidationInfo) -> FixAuthorOutput:
        ctx: dict[str, Any] = info.context or {}
        if "fix_context" not in ctx:
            return self
        from janus.agents.fix_rules import split_errors  # avoid an import cycle

        whole, per_draft = split_errors(self, ctx["fix_context"])
        if whole:  # the output itself is wrong (unknown or repeated ids): retry it all
            raise ValueError("; ".join(whole))
        self.fixes = [d for d in self.fixes if d.cluster_id not in per_draft]
        self._invalid = {cid: "; ".join(errors) for cid, errors in per_draft.items()}
        return self

    def merge_retry(self, retry: FixAuthorOutput) -> None:
        """Take the retry's answers for the clusters that were invalid here."""
        retried = set(self._invalid)
        self.fixes += [d for d in retry.fixes if d.cluster_id in retried]
        self.cannot_fix += [c for c in retry.cannot_fix if c.cluster_id in retried]
        answered = {d.cluster_id for d in retry.fixes} | {c.cluster_id for c in retry.cannot_fix}
        self._invalid = {
            cid: retry.invalid.get(cid, error)
            for cid, error in self._invalid.items()
            if cid in retry.invalid or cid not in answered
        }


# ---- Proposals (code) ------------------------------------------------------------------


class PatchEdit(BaseModel):
    model_config = ConfigDict(frozen=True)

    page_index: int
    selector: str
    kind: Literal["html", "attr"]
    before_html: str
    """The snapshot the Fix Author was shown (complete element, or its opening tag)."""
    after_html: str | None = None
    set: dict[str, str] = {}
    remove: list[str] = []


class FixProposal(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    """<cluster_id>-a<attempt>"""
    cluster_id: str
    attempt: int
    patch_type: PatchType
    edits: list[PatchEdit] = []
    css: str | None = None
    rationale: str
    wcag_sc: list[str]
    """Copied from the cluster; never written by the model."""
    wording_review: list[str] = []
    """New accessible-name text not found on the page: a human should confirm the wording."""

    @property
    def target_selector(self) -> str:
        return self.edits[0].selector if self.edits else "(css)"


# ---- Verification (deterministic) ------------------------------------------------------

VerifyStatus = Literal["verified", "rejected", "needs_human"]
FindingStatus = Literal["verified", "needs_human", "not_attempted", "rejected"]


class FindingOutcome(BaseModel):
    """What happened to one finding (evidence item) of an issue."""

    model_config = ConfigDict(frozen=True)

    evidence_id: str
    kind: str
    page_index: int
    status: FindingStatus
    reason: str = ""
    covered_by: list[str] = []
    """axe rules that report the same problem per element (an accessibility-tree finding with
    no selector): it takes the outcome of those findings in the same issue."""


class NewViolation(BaseModel):
    model_config = ConfigDict(frozen=True)

    page_index: int
    source: Literal["axe", "keyboard", "aria"]
    kind: str
    target: str
    detail: str


class CheckResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    page_index: int
    check: str
    """e.g. axe:label, keyboard:invisible_focus, aria:unnamed_button, placeholder."""
    before: int
    """Targeted findings before the patch (same fresh load)."""
    after: int
    determinate: bool = True
    detail: str = ""


class AppliedEdit(BaseModel):
    model_config = ConfigDict(frozen=True)

    page_index: int
    selector: str
    new_selector: str
    before_html: str
    after_html: str
    """The element's outerHTML as the browser produced it after the patch."""


class Verification(BaseModel):
    status: VerifyStatus
    reason: str
    checks: list[CheckResult] = []
    violations_before: int = 0
    """Targeted findings before (sum over checks and pages)."""
    violations_after: int = 0
    new_violations: list[NewViolation] = []
    warnings: list[str] = []
    """New best-practice / candidate findings: reported, not a rejection."""
    applied: list[AppliedEdit] = []
    css: str | None = None
    evidence: list[str] = []
    """Before/after screenshot paths."""
    pages: list[int] = []
    findings: list[FindingOutcome] = []
    """One per targeted finding: verified, needs_human (soft or undetermined check) or
    rejected (the whole patch was)."""


# ---- Per-issue state -------------------------------------------------------------------

RemediationStatus = Literal[
    "pending", "verified", "partly_fixed", "rejected", "needs_human", "not_attempted"
]
"""partly_fixed: the fix verified for some findings; the others need a person or have no
automatic fix (see `findings`)."""


class Attempt(BaseModel):
    proposal: FixProposal
    verification: Verification | None = None


class Target(BaseModel):
    model_config = ConfigDict(frozen=True)

    page_index: int
    selector: str


class RemediationItem(BaseModel):
    cluster_id: str
    status: RemediationStatus = "pending"
    reason: str | None = None
    kinds: list[str] = []
    """Fixable finding kinds in the cluster (axe rule ids / tool kinds)."""
    human_kinds: list[str] = []
    """Kinds in the cluster that a DOM patch cannot fix, or that have no automatic fix yet
    while other kinds in it do; a verified fix then settles as partly_fixed."""
    patch_types: list[PatchType] = []
    targets: list[Target] = []
    evidence_ids: list[str] = []
    """Targeted evidence (the findings a verified fix must remove)."""
    untargeted: list[FindingOutcome] = []
    """Findings of the cluster (and clusters merged into it) that no fix targets, with why."""
    findings: list[FindingOutcome] = []
    """Final outcome of every finding (targeted and untargeted), set when the item settles."""
    attempts: list[Attempt] = []
    routed_without_ai: bool = False
    """Decided by code (no Fix Author call)."""
    combined_ok: bool | None = None
    """Set by the final re-audit with all verified fixes applied together."""
    decline_retry: bool = False
    """Declined by the Fix Author on its first try and sent once to the next model in the
    chain (fixability.RETRY_ON_DECLINE)."""

    @property
    def last(self) -> Attempt | None:
        return self.attempts[-1] if self.attempts else None


# ---- Final combined re-audit -----------------------------------------------------------


class ClusterAfter(BaseModel):
    """A cluster's findings on the re-audited pages: at detection vs with all fixes applied."""

    before: int
    after: int


class FinalAudit(BaseModel):
    """All verified fixes applied together on fresh loads, then axe + aria + keyboard again.
    Stricter than per-fix verification: fixes that conflict are downgraded."""

    ran: bool
    skipped_reason: str | None = None
    pages: list[int] = []
    """Pages re-audited (those with at least one verified fix)."""
    evidence: dict[int, list[EvidenceItem]] = {}
    """Deterministic evidence per re-audited page, with every verified fix applied."""
    downgraded: dict[str, str] = {}
    """cluster id -> why its verified fix failed the combined re-audit."""
    clusters: dict[str, ClusterAfter] = {}
    errors: list[str] = []
