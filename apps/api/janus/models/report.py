"""Report models (SPEC §6, Crew D).

The Report is built by code (`janus/agents/report.py`); the Compliance Reporter writes only
`ReportDraft` prose and the Honesty Critic only `CriticReview`. Validation context:

- ReportDraft: {"refs": set[str], "cluster_ids": set[str], "numbers": set[str],
                "banned": list[str]}
- CriticReview: {"claim_ids": set[str]}
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

from janus.core.honesty import (
    DEFAULT_BANNED,
    find_banned,
    neutralize,
    unsupported_numbers,
)
from janus.models.agents import _clean_id, _clean_ids  # pyright: ignore[reportPrivateUsage]
from janus.models.remediation import ClusterAfter

SCAN_REF = "scan"
"""A ref for claims about the scan as a whole (pages audited, budgets)."""


class ChecklistItem(BaseModel):
    """One "what automated testing can't tell you" item (static, code-written)."""

    model_config = ConfigDict(frozen=True)

    id: str
    title: str
    why: str
    wcag_sc: list[str] = []
    triggered_by: list[str] = []
    """Why a conditional item was included (empty for items that are always included)."""


# ---- LLM output ---------------------------------------------------------------------------


class Claim(BaseModel):
    text: str = Field(min_length=1, max_length=400)
    refs: list[str] = Field(min_length=1)
    """Finding, cluster or fix ids (or "scan") that support the claim."""

    _refs = field_validator("refs", mode="before")(_clean_ids)


class IssueExplanation(BaseModel):
    cluster_id: str
    _id = field_validator("cluster_id", mode="before")(_clean_id)
    plain_language: str = Field(min_length=1, max_length=500)
    refs: list[str] = Field(min_length=1)

    _refs = field_validator("refs", mode="before")(_clean_ids)


class ReportDraft(BaseModel):
    executive_summary: list[Claim] = Field(min_length=1, max_length=5)
    issue_explanations: list[IssueExplanation] = []
    next_steps: list[Claim] = Field(default=[], max_length=5)

    def texts(self) -> list[tuple[str, str, list[str]]]:
        """(claim id, text, refs) for every claim."""
        return (
            [(f"summary[{n}]", c.text, c.refs) for n, c in enumerate(self.executive_summary)]
            + [(f"issue:{e.cluster_id}", e.plain_language, e.refs) for e in self.issue_explanations]
            + [(f"next[{n}]", c.text, c.refs) for n, c in enumerate(self.next_steps)]
        )

    @model_validator(mode="after")
    def _honest(self, info: ValidationInfo) -> ReportDraft:
        ctx: dict[str, Any] = info.context or {}
        errors: list[str] = []
        banned: list[str] = list(ctx.get("banned", DEFAULT_BANNED))
        refs: set[str] | None = ctx.get("refs")
        numbers: set[str] | None = ctx.get("numbers")
        clusters: set[str] | None = ctx.get("cluster_ids")
        for cid, text, claim_refs in self.texts():
            hits = find_banned(text, banned)
            if hits:
                errors.append(
                    f"{cid} uses banned wording {hits}: automated checks can't establish "
                    "conformance; describe what was found and fixed instead"
                )
            if refs is not None:
                unknown = sorted(set(claim_refs) - refs)
                if unknown:
                    errors.append(f"{cid} cites unknown ids {unknown}; cite ids from the input")
            if numbers is not None:
                bad = unsupported_numbers(text, numbers)
                if bad:
                    errors.append(
                        f"{cid} uses numbers not in the scan data {bad}; use only the counts "
                        "and scores given"
                    )
        if clusters is not None:
            ids = [e.cluster_id for e in self.issue_explanations]
            unknown = sorted(set(ids) - clusters)
            if unknown:
                errors.append(f"issue_explanations for unknown clusters {unknown}")
            if len(set(ids)) != len(ids):
                errors.append("explain each cluster at most once")
        if errors:
            raise ValueError("; ".join(errors))
        return self


CriticRule = Literal["overclaim", "unsupported", "score_mismatch", "legal_advice", "other"]


_CLAIM_ID = re.compile(r"^\s*\[?(summary\[\d+\]|issue:[\w-]+|next\[\d+\])")


def _claim_id(value: object) -> object:
    """Models sometimes copy the whole claim line ("summary[1]: Fix ..."); keep the id."""
    if isinstance(value, str) and (m := _CLAIM_ID.match(value)):
        return m.group(1)
    return value


class CriticViolation(BaseModel):
    claim: str
    """The claim id, e.g. summary[0], issue:c3, next[1]."""
    rule: CriticRule
    explanation: str = Field(max_length=300)
    """The critic may quote the wording it objects to; banned phrases are replaced, so the
    report never carries them, even inside a quotation."""

    _id = field_validator("claim", mode="before")(_claim_id)

    @field_validator("explanation", mode="after")
    @classmethod
    def _neutral(cls, value: str) -> str:
        return neutralize(value)


class CriticReview(BaseModel):
    violations: list[CriticViolation] = []

    @model_validator(mode="after")
    def _known_claims(self, info: ValidationInfo) -> CriticReview:
        ctx: dict[str, Any] = info.context or {}
        known: set[str] | None = ctx.get("claim_ids")
        if known is not None:
            unknown = sorted({v.claim for v in self.violations} - known)
            if unknown:
                raise ValueError(f"unknown claim ids {unknown}; use the ids given")
        return self


# ---- the report (code) --------------------------------------------------------------------

IssueStatus = Literal["fixed_verified", "partly_fixed", "needs_human", "not_attempted", "open"]


class CriticResult(BaseModel):
    ran: bool = False
    passes: int = 0
    """Honesty Critic reviews run (at most 1; then at most one revision)."""
    violations: list[CriticViolation] = []
    revised: bool = False
    dropped: list[str] = []
    """Claim ids replaced by deterministic text because they stayed flagged."""
    note: str | None = None


class ReportFinding(BaseModel):
    """One finding of an issue and what happened to it."""

    kind: str
    status: Literal["verified", "needs_human", "not_attempted", "rejected"]
    reason: str = ""


class ReportIssue(BaseModel):
    cluster_id: str
    title: str
    wcag_sc: list[str]
    impact: str
    confidence: str
    pages: list[str]
    status: IssueStatus
    reason: str | None = None
    fix_id: str | None = None
    explanation: str
    refs: list[str]
    after: ClusterAfter | None = None
    """Findings on the re-audited pages at detection vs with all verified fixes applied."""
    findings: list[ReportFinding] = []
    """Per finding (kind), when the issue was selected for fixing."""


class ReportFix(BaseModel):
    fix_id: str
    cluster_id: str
    patch_type: str
    attempts: int
    checks: list[str]
    """e.g. "page 0 axe:label: 1 → 0"."""
    wording_review: list[str] = []
    evidence: list[str] = []
    still_open: list[str] = []
    """For a partly fixed issue: the findings the fix left for a person ("kind: why")."""


class NeedsHuman(BaseModel):
    cluster_id: str
    title: str
    reason: str


class NotAudited(BaseModel):
    url: str
    reason: str


class Report(BaseModel):
    origin: Literal["ai", "deterministic"]
    origin_note: str | None = None
    """Why the report was written from templates, when it was."""
    ai_banner: str | None = None
    score_before: int | None
    score_after: int | None
    score_note: str | None = None
    score_method: str
    pages_audited: list[str]
    pages_not_audited: list[NotAudited] = []
    partial_reason: str | None = None
    summary: list[Claim]
    issues: list[ReportIssue]
    verified_fixes: list[ReportFix] = []
    needs_human: list[NeedsHuman] = []
    next_steps: list[Claim] = []
    manual_checklist: list[ChecklistItem]
    critic: CriticResult = CriticResult()
    disclaimer: str
