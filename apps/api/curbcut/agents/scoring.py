"""The automated-check score (0-100), computed by code (never by an LLM).

Per audited page: 100 minus a weight for each distinct (source, rule/kind) found on it,
floored at 0. Only deterministic evidence counts (axe, aria snapshot, keyboard walk), so the
"after" score from the combined re-audit measures the same things as the "before" score.
Vision verdicts and specialist judgments are LLM opinions and are not scored.

Weight = impact (critical 15, serious 8, moderate 4, minor 1) x confidence (violation 1,
candidate 0.5, best practice 0.25). The site score is the mean over audited pages.

It is a summary of what automated checks found, not a measure of conformance.
"""

from __future__ import annotations

from collections.abc import Iterable

from curbcut.models.aria import Confidence
from curbcut.models.axe import Impact
from curbcut.models.evidence import CONFIDENCE_RANK, IMPACT_RANK, EvidenceItem

IMPACT_WEIGHT: dict[Impact, float] = {"critical": 15, "serious": 8, "moderate": 4, "minor": 1}
CONFIDENCE_WEIGHT: dict[Confidence, float] = {
    "violation": 1.0,
    "candidate": 0.5,
    "best_practice": 0.25,
}
SCORED_SOURCES = frozenset({"axe", "aria", "keyboard"})
SCORE_METHOD = (
    "Automated-check score: each audited page starts at 100 and loses points for each distinct "
    "rule that automated checks flagged (critical 15, serious 8, moderate 4, minor 1; halved "
    "for findings that need review, quartered for best practices). The site score is the "
    "average over audited pages. It summarizes automated findings only; it does not measure "
    "conformance."
)


def scored(item: EvidenceItem) -> bool:
    return item.source in SCORED_SOURCES and ":j" not in item.id


def penalties(evidence: Iterable[EvidenceItem]) -> dict[tuple[str, str], float]:
    """(source, kind) -> weight, using the worst impact and confidence seen for that pair."""
    worst: dict[tuple[str, str], tuple[Impact, Confidence]] = {}
    for item in evidence:
        if not scored(item):
            continue
        key = (item.source, item.kind)
        impact, confidence = worst.get(key, (item.impact, item.confidence))
        if IMPACT_RANK[item.impact] > IMPACT_RANK[impact]:
            impact = item.impact
        if CONFIDENCE_RANK[item.confidence] > CONFIDENCE_RANK[confidence]:
            confidence = item.confidence
        worst[key] = (impact, confidence)
    return {k: IMPACT_WEIGHT[i] * CONFIDENCE_WEIGHT[c] for k, (i, c) in worst.items()}


def page_score(evidence: Iterable[EvidenceItem]) -> int:
    return max(0, round(100 - sum(penalties(evidence).values())))


def site_score(pages: Iterable[Iterable[EvidenceItem]]) -> int | None:
    scores = [page_score(p) for p in pages]
    return round(sum(scores) / len(scores)) if scores else None
