"""Payload schemas for every live event type (core/events.EVENT_TYPES).

The frontend's types are generated from these through OpenAPI (`ScanEventFrame`, a union
discriminated by `type`). Tests validate every emitted payload strictly (`validate_payload`);
in production a mismatch is only logged, because the stream must never stop for a schema slip.
Failures carry `{code, message}` from core/failures.py, never exception text.

Rows written before a schema change keep their old shape, so readers must treat every field as
possibly missing (most fields here are optional for that reason too).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, create_model


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Failure(_Payload):
    code: str
    message: str


Page = str | int
"""A page URL, or a page index (element snapshots)."""


# ---- scan --------------------------------------------------------------------------------


class ScanStartedPayload(_Payload):
    url: str
    page_budget: int
    ai: bool


class ScanFinishedPayload(_Payload):
    status: str
    pages: int
    clusters: int
    selected: int
    verified: int
    score_before: int | None = None
    score_after: int | None = None
    tokens: int
    seconds: float


class ScanFailedPayload(_Failure):
    pass


class AiUnavailablePayload(_Failure):
    pass


class BudgetExceededPayload(_Payload):
    kind: str
    used: float | None = None
    limit: float | None = None


class StepStartedPayload(_Payload):
    step: str


class StepFinishedPayload(_Payload):
    step: str
    seconds: float


class PersistFailedPayload(_Failure):
    stage: str


# ---- tools and detection -----------------------------------------------------------------


class ToolStartedPayload(_Payload):
    tool: str
    page: Page | None = None


class ToolFinishedPayload(_Payload):
    tool: str
    page: Page | None = None
    violations: int | None = None
    needs_review: int | None = None
    issues: int | None = None
    headings: int | None = None
    stops: int | None = None
    ended_by: str | None = None
    images: int | None = None
    captured: int | None = None
    candidates: int | None = None
    skipped: int | None = None
    robots: str | None = None


class ToolFailedPayload(_Failure):
    tool: str
    page: Page | None = None


class CrawlPlannedPayload(_Payload):
    origin: str
    pages: list[str]


class PageNotAuditedPayload(_Failure):
    page: str


class PageDetectedPayload(_Payload):
    page: str
    evidence: int
    dismissed: int
    agents_run: list[str]
    tool_errors: list[str]


class ClusterCreatedPayload(_Payload):
    clusters: int
    from_auditor: int
    evidence: int


class TriageSelectedPayload(_Payload):
    selected: list[str]
    origin: str


# ---- remediation ---------------------------------------------------------------------------


class FixPreparedPayload(_Payload):
    cluster_id: str
    fixable: bool
    status: str
    reason: str | None = None
    targets: int


class RemediationStoppedPayload(_Payload):
    reason: str
    issues: list[str]


class FixNeedsHumanPayload(_Payload):
    cluster_id: str
    reason: str | None = None


class FixPartlyFixedPayload(_Payload):
    cluster_id: str
    verified_kinds: list[str] = []
    open_kinds: list[str] = []
    reason: str | None = None


class FixProposedPayload(_Payload):
    cluster_id: str
    attempt: int
    patch_type: str
    edits: int
    wording_review: list[str] = []


class VerifyStartedPayload(_Payload):
    cluster_id: str
    attempt: int


class VerifyFinishedPayload(_Payload):
    cluster_id: str
    attempt: int
    status: Literal["verified", "rejected", "needs_human"]
    before: int
    after: int
    new: int


class FixRetryPayload(_Payload):
    cluster_ids: list[str]
    reason: Literal["rejected", "declined"] | None = None
    """`declined`: issues the Fix Author declined on their first try, sent once to the next
    model in the chain. Missing on older rows (rejected fixes)."""


class AuditError(_Failure):
    page: int


class AuditFinalPayload(_Payload):
    pages: list[int]
    score_before: int | None = None
    score_after: int | None = None
    downgraded: list[str]
    errors: list[AuditError]


# ---- reporting -----------------------------------------------------------------------------


class ReportDraftedPayload(_Payload):
    origin: Literal["ai", "deterministic"]
    code: str | None = None
    reason: str | None = None


class CriticViolationOut(_Payload):
    claim: str
    rule: str
    explanation: str


class CriticFinishedPayload(_Payload):
    passed: bool
    violations: list[CriticViolationOut]


class ReportRevisedPayload(_Payload):
    pass


class ReportWithheldPayload(_Failure):
    pass


class ReportFinalPayload(_Payload):
    origin: Literal["ai", "deterministic"]
    critic_passes: int
    dropped: list[str]
    banned_hits: int


# ---- agents and the LLM layer ----------------------------------------------------------------


class AgentPayload(_Payload):
    """agent.started / agent.finished / agent.failed: the agent's input summary, plus the
    served model (finished) or the failure (failed)."""

    page: str | None = None
    evidence: int | None = None
    stops: int | None = None
    snapshot_chars: int | None = None
    images: int | None = None
    pages: int | None = None
    candidates: int | None = None
    page_budget: int | None = None
    clusters: int | None = None
    issues: list[str] | None = None
    retries: int | None = None
    validation_retry: bool | None = None
    """Fix Author: a second call only for the issues whose draft broke a rule."""
    decline_retry: bool | None = None
    """Fix Author: one call on the next model for issues declined on their first try."""
    revision: bool | None = None
    claims: int | None = None
    served_model: str | None = None
    attempts: int | None = None
    fallback: bool | None = None
    replayed: bool | None = None
    code: str | None = None
    message: str | None = None


class LlmInvalidOutputPayload(_Failure):
    attempt: int
    fields: list[str]


class LlmJsonTailIgnoredPayload(_Payload):
    """A reply was a complete JSON object followed by stray characters; the tail was ignored and
    the object validated as usual. `chars` is the tail's length (never its text)."""

    attempt: int
    chars: int


class LlmUnavailablePayload(_Failure):
    family: str


class LlmFallbackPayload(_Payload):
    family: str
    requested: str
    served: str


class ProviderExhaustedPayload(_Payload):
    provider: str
    model: str
    until: str
    code: str
    remaining: dict[str, list[str]]


PAYLOADS: dict[str, type[BaseModel]] = {
    "scan.started": ScanStartedPayload,
    "scan.finished": ScanFinishedPayload,
    "scan.failed": ScanFailedPayload,
    "ai.unavailable": AiUnavailablePayload,
    "budget.exceeded": BudgetExceededPayload,
    "step.started": StepStartedPayload,
    "step.finished": StepFinishedPayload,
    "tool.started": ToolStartedPayload,
    "tool.finished": ToolFinishedPayload,
    "tool.failed": ToolFailedPayload,
    "crawl.planned": CrawlPlannedPayload,
    "page.not_audited": PageNotAuditedPayload,
    "page.detected": PageDetectedPayload,
    "cluster.created": ClusterCreatedPayload,
    "triage.selected": TriageSelectedPayload,
    "fix.prepared": FixPreparedPayload,
    "remediation.stopped": RemediationStoppedPayload,
    "fix.needs_human": FixNeedsHumanPayload,
    "fix.partly_fixed": FixPartlyFixedPayload,
    "fix.proposed": FixProposedPayload,
    "verify.started": VerifyStartedPayload,
    "verify.finished": VerifyFinishedPayload,
    "fix.retry": FixRetryPayload,
    "audit.final": AuditFinalPayload,
    "report.drafted": ReportDraftedPayload,
    "critic.finished": CriticFinishedPayload,
    "report.revised": ReportRevisedPayload,
    "report.withheld": ReportWithheldPayload,
    "report.final": ReportFinalPayload,
    "agent.started": AgentPayload,
    "agent.finished": AgentPayload,
    "agent.failed": AgentPayload,
    "llm.invalid_output": LlmInvalidOutputPayload,
    "llm.json_tail_ignored": LlmJsonTailIgnoredPayload,
    "llm.unavailable": LlmUnavailablePayload,
    "llm.fallback": LlmFallbackPayload,
    "provider.exhausted": ProviderExhaustedPayload,
    "persist.failed": PersistFailedPayload,
}


def _frame_name(type_: str) -> str:
    return "".join(part.capitalize() for part in type_.replace("_", ".").split(".")) + "Event"


def _frame(type_: str, payload: type[BaseModel]) -> type[BaseModel]:
    return create_model(
        _frame_name(type_),
        __doc__=f"A `{type_}` event (the data of a `scan_event` SSE frame).",
        id=(int, ...),
        ts=(datetime, ...),
        type=(Literal[type_], ...),  # pyright: ignore[reportInvalidTypeForm]
        agent=(str, ...),
        payload=(payload, ...),
    )


FRAMES: list[type[BaseModel]] = [_frame(t, p) for t, p in PAYLOADS.items()]

_FRAME_UNION: Any = Union[tuple(FRAMES)]  # noqa: UP007 - built at runtime from PAYLOADS
ScanEventFrame: Any = Annotated[_FRAME_UNION, Field(discriminator="type")]
"""The data of one `scan_event` SSE frame: a union discriminated by `type`."""

_ADAPTERS: dict[str, TypeAdapter[Any]] = {t: TypeAdapter(p) for t, p in PAYLOADS.items()}


def validate_payload(type_: str, payload: dict[str, Any]) -> None:
    """Raise pydantic.ValidationError (or KeyError for an unknown type) on a schema mismatch."""
    _ADAPTERS[type_].validate_python(payload)
