"""Turn tool results (and specialist judgments) into EvidenceItems, and render prompt digests."""

from __future__ import annotations

from collections.abc import Iterable

from curbcut.models.agents import (
    JUDGMENT_SC,
    VISION_VERDICTS,
    JudgmentFinding,
    SpecialistFinding,
    VisionReview,
)
from curbcut.models.aria import AriaSnapshotResult, Confidence
from curbcut.models.axe import AxeResult, Impact
from curbcut.models.evidence import EvidenceItem, EvidenceSource
from curbcut.models.keyboard import KeyboardWalkResult
from curbcut.models.vision import ImageCapture

MAX_SELECTORS = 10

# Deterministic default impact per non-axe finding kind (axe reports its own impact).
KIND_IMPACT: dict[str, Impact] = {
    "focus_trap": "critical",
    "unreachable_interactive": "serious",
    "invisible_focus": "serious",
    "positive_tabindex": "moderate",
    "focus_removed": "serious",
    "unnamed_button": "serious",
    "unnamed_link": "serious",
    "unnamed_form_control": "serious",
    "generic_link_text": "moderate",
    "alt_missing": "critical",
    "alt_not_descriptive": "serious",
    "alt_inaccurate": "serious",
    "decorative_but_meaningful": "serious",
    "alt_should_be_empty": "minor",
    "image_of_text": "moderate",
    "placeholder_as_label": "serious",
    "ambiguous_link_text": "moderate",
    "aria_misuse": "serious",
    "heading_not_descriptive": "minor",
    "illogical_focus_order": "moderate",
}
_CONFIDENCE_IMPACT: dict[Confidence, Impact] = {
    "violation": "serious",
    "candidate": "moderate",
    "best_practice": "minor",
}


def _impact(kind: str, confidence: Confidence) -> Impact:
    if confidence == "best_practice":
        return "minor"
    return KIND_IMPACT.get(kind, _CONFIDENCE_IMPACT[confidence])


def _selectors(raw: Iterable[str]) -> tuple[list[str], int]:
    unique = list(dict.fromkeys(s for s in raw if s))
    return unique[:MAX_SELECTORS], len(unique)


def from_axe(page_index: int, result: AxeResult) -> list[EvidenceItem]:
    items: list[EvidenceItem] = []
    for review, findings in ((False, result.violations), (True, result.incomplete)):
        for f in findings:
            selectors, count = _selectors(" ".join(n.target) for n in f.nodes)
            confidence: Confidence = (
                "best_practice" if f.best_practice else "candidate" if review else "violation"
            )
            items.append(
                EvidenceItem(
                    id=f"axe:p{page_index}:{f.rule_id}" + (":review" if review else ""),
                    source="axe",
                    page_index=page_index,
                    page_url=result.url,
                    kind=f.rule_id,
                    wcag_sc=list(f.wcag_sc),
                    confidence=confidence,
                    impact=f.impact or "moderate",
                    selectors=selectors,
                    instances=max(count, 1),
                    detail=("Needs review: " if review else "") + f.help,
                    help_url=f.help_url,
                )
            )
    return items


def from_aria(page_index: int, result: AriaSnapshotResult) -> list[EvidenceItem]:
    return [
        EvidenceItem(
            id=f"aria:p{page_index}:{i}",
            source="aria",
            page_index=page_index,
            page_url=result.url,
            kind=issue.kind,
            wcag_sc=list(issue.wcag_sc),
            confidence=issue.confidence,
            impact=_impact(issue.kind, issue.confidence),
            selectors=[issue.selector] if issue.selector else [],
            instances=1,
            detail=issue.detail + (f' (name: "{issue.name}")' if issue.name else ""),
        )
        for i, issue in enumerate(result.issues)
    ]


def from_keyboard(page_index: int, result: KeyboardWalkResult) -> list[EvidenceItem]:
    items: list[EvidenceItem] = []
    for i, issue in enumerate(result.issues):
        selectors, count = _selectors(issue.selectors)
        items.append(
            EvidenceItem(
                id=f"kb:p{page_index}:{i}",
                source="keyboard",
                page_index=page_index,
                page_url=result.url,
                kind=issue.kind,
                wcag_sc=list(issue.wcag_sc),
                confidence=issue.confidence,
                impact=_impact(issue.kind, issue.confidence),
                selectors=selectors,
                instances=max(count, 1),
                detail=issue.detail,
            )
        )
    return items


def from_vision(page_index: int, capture: ImageCapture, review: VisionReview) -> list[EvidenceItem]:
    """Vision Inspector verdicts become *candidate* evidence (LLM judgment, never 'violation')."""
    items: list[EvidenceItem] = []
    by_selector = {c.info.selector: c.info for c in capture.captured}
    for i, judgment in enumerate(review.images):
        mapped = VISION_VERDICTS.get(judgment.verdict)
        info = by_selector.get(judgment.selector)
        if mapped is None or info is None:
            continue
        kind, sc = mapped
        alt = "absent" if info.alt is None else f'"{info.alt}"'
        suggestion = (
            f' Suggested alt: "{judgment.suggested_alt}".'
            if judgment.suggested_alt is not None
            else ""
        )
        items.append(
            EvidenceItem(
                id=f"vis:p{page_index}:{i}",
                source="vision",
                page_index=page_index,
                page_url=capture.url,
                kind=kind,
                wcag_sc=list(sc),
                confidence="candidate",
                impact=_impact(kind, "candidate"),
                selectors=[judgment.selector],
                instances=1,
                detail=(
                    f"Image shows: {judgment.description} Current alt: {alt}. "
                    f"{judgment.rationale}{suggestion}"
                ),
            )
        )
    return items


def from_judgments(
    page_index: int, page_url: str, source: EvidenceSource, judgments: list[JudgmentFinding]
) -> list[EvidenceItem]:
    """Specialist judgments with no deterministic evidence become candidate evidence."""
    prefix = {"aria": "aria", "keyboard": "kb", "axe": "axe", "vision": "vis"}[source]
    items: list[EvidenceItem] = []
    for i, j in enumerate(judgments):
        selectors, count = _selectors(j.selectors)
        items.append(
            EvidenceItem(
                id=f"{prefix}:p{page_index}:j{i}",
                source=source,
                page_index=page_index,
                page_url=page_url,
                kind=j.kind,
                wcag_sc=list(JUDGMENT_SC[j.kind]),
                confidence="candidate",
                impact=_impact(j.kind, "candidate"),
                selectors=selectors,
                instances=max(count, 1),
                detail=f'{j.title}. {j.user_impact} (re: "{j.quote}")',
            )
        )
    return items


def dismissed_ids(items: list[EvidenceItem], findings: list[SpecialistFinding]) -> set[str]:
    """Candidate items a specialist judged fine in context. Violations can never be dismissed."""
    candidates = {i.id for i in items if i.confidence == "candidate"}
    return {e for f in findings if f.false_positive for e in f.evidence_ids if e in candidates}


def digest(items: Iterable[EvidenceItem], *, max_detail: int = 220) -> str:
    """Compact one-line-per-item rendering for prompts."""
    lines: list[str] = []
    for item in items:
        sc = ",".join(item.wcag_sc) or "none (best practice)"
        targets = ", ".join(item.selectors) or "-"
        more = (
            f" (+{item.instances - len(item.selectors)} more)"
            if item.instances > len(item.selectors) and item.selectors
            else ""
        )
        detail = (
            item.detail if len(item.detail) <= max_detail else item.detail[: max_detail - 1] + "…"
        )
        lines.append(
            f"[{item.id}] {item.source}/{item.kind} | {item.confidence} | {item.impact} | "
            f"SC {sc} | page {item.page_index} | {item.instances}x | targets: {targets}{more} | "
            f"{detail}"
        )
    return "\n".join(lines) if lines else "(no findings)"
