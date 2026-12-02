"""Clusters and triage: computed fields, the deterministic baseline, and LLM-draft finalisation.

The LLM decides *grouping, wording and judgment ratings*. Everything countable or criterion-like
(WCAG SC, impact, confidence, pages, reach, score, ranking, selection) is computed here.
The baseline is the full answer when no LLM is available (SPEC §10 graceful degradation).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from curbcut.models.agents import (
    ClusterDraft,
    FixEffort,
    IssueCluster,
    TriagedIssue,
    TriageDraft,
    TriageItem,
)
from curbcut.models.aria import Confidence
from curbcut.models.axe import Impact
from curbcut.models.evidence import CONFIDENCE_RANK, IMPACT_RANK, EvidenceItem, EvidenceSource

_SOURCE_ORDER: dict[EvidenceSource, int] = {"axe": 0, "keyboard": 1, "aria": 2, "vision": 3}
_IMPACT_TO_USER: dict[Impact, int] = {"critical": 5, "serious": 4, "moderate": 3, "minor": 2}
_EFFORT_FACTOR: dict[FixEffort, float] = {"low": 1.0, "medium": 0.8, "high": 0.6}
_CONFIDENCE_FACTOR: dict[Confidence, float] = {
    "violation": 1.0,
    "candidate": 0.75,
    "best_practice": 0.4,
}

KIND_TITLES: dict[str, str] = {
    "focus_trap": "Keyboard focus gets trapped",
    "unreachable_interactive": "Interactive elements can't be reached by keyboard",
    "invisible_focus": "Keyboard focus is not visible",
    "positive_tabindex": "Positive tabindex changes the focus order",
    "focus_removed": "Scripts remove keyboard focus from controls",
    "unnamed_button": "Buttons without an accessible name",
    "unnamed_link": "Links without an accessible name",
    "unnamed_form_control": "Form fields without an accessible name",
    "generic_link_text": "Link text doesn't describe the destination",
    "skipped_heading_level": "Heading levels are skipped",
    "missing_h1": "Page has no top-level heading",
    "multiple_h1": "Page has more than one top-level heading",
    "no_main_landmark": "Page has no main landmark",
    "duplicate_landmark_unlabeled": "Repeated landmarks are not labelled",
    "alt_missing": "Images have no text alternative",
    "alt_not_descriptive": "Image alt text doesn't describe the image",
    "alt_inaccurate": "Image alt text is inaccurate",
    "alt_should_be_empty": "Decorative images are announced",
    "decorative_but_meaningful": "Meaningful images are hidden from screen readers",
    "image_of_text": "Text is presented as an image",
    "placeholder_as_label": "Form fields rely on placeholder text as the label",
    "ambiguous_link_text": "Link text is ambiguous out of context",
    "aria_misuse": "ARIA is used incorrectly",
    "heading_not_descriptive": "Headings don't describe their sections",
    "illogical_focus_order": "Focus order doesn't follow the visual order",
}


def _max_impact(values: Iterable[Impact]) -> Impact:
    return max(values, key=IMPACT_RANK.__getitem__)


def _max_confidence(values: Iterable[Confidence]) -> Confidence:
    return max(values, key=CONFIDENCE_RANK.__getitem__)


def build_cluster(
    cluster_id: str,
    *,
    title: str,
    root_cause: str,
    items: list[EvidenceItem],
    origin: str,
) -> IssueCluster:
    if not items:
        raise ValueError("a cluster needs at least one evidence item")
    pages = sorted(
        {i.page_url for i in items},
        key=lambda u: min(x.page_index for x in items if x.page_url == u),
    )
    sources: list[EvidenceSource] = sorted({i.source for i in items}, key=_SOURCE_ORDER.__getitem__)
    return IssueCluster(
        id=cluster_id,
        title=title,
        root_cause=root_cause,
        evidence_ids=[i.id for i in items],
        source_agents=sources,
        wcag_sc=sorted({sc for i in items for sc in i.wcag_sc}, key=_sc_key),
        impact=_max_impact(i.impact for i in items),
        confidence=_max_confidence(i.confidence for i in items),
        pages=pages,
        page_count=len(pages),
        selectors=list(dict.fromkeys(s for i in items for s in i.selectors))[:20],
        origin="auditor" if origin == "auditor" else "baseline",
    )


def _sc_key(sc: str) -> tuple[int, ...]:
    return tuple(int(p) for p in sc.split(".") if p.isdigit())


def _baseline_title(kind: str, items: list[EvidenceItem]) -> str:
    if kind in KIND_TITLES:
        return KIND_TITLES[kind]
    detail = items[0].detail.removeprefix("Needs review: ")
    return detail[:120] if detail else kind.replace("_", " ").replace("-", " ").capitalize()


def _group_baseline(evidence: list[EvidenceItem]) -> list[tuple[str, list[EvidenceItem]]]:
    groups: dict[tuple[EvidenceSource, str, bool], list[EvidenceItem]] = defaultdict(list)
    for item in evidence:
        review = item.id.endswith(":review")
        groups[(item.source, item.kind, review)].append(item)
    ordered = sorted(
        groups.items(),
        key=lambda kv: (
            -IMPACT_RANK[_max_impact(i.impact for i in kv[1])],
            -CONFIDENCE_RANK[_max_confidence(i.confidence for i in kv[1])],
            _SOURCE_ORDER[kv[0][0]],
            kv[0][1],
            kv[0][2],
        ),
    )
    return [(kind, items) for (_, kind, _), items in ordered]


def baseline_clusters(evidence: list[EvidenceItem], *, start: int = 1) -> list[IssueCluster]:
    """One cluster per (source, kind) across pages: the no-LLM answer."""
    return [
        build_cluster(
            f"c{start + n}",
            title=_baseline_title(kind, items),
            root_cause="",
            items=items,
            origin="baseline",
        )
        for n, (kind, items) in enumerate(_group_baseline(evidence))
    ]


def finalize_clusters(
    drafts: list[ClusterDraft], evidence: list[EvidenceItem]
) -> list[IssueCluster]:
    """Auditor clusters first, then baseline clusters for any evidence the Auditor left out."""
    by_id = {e.id: e for e in evidence}
    clusters = [
        build_cluster(
            f"c{n + 1}",
            title=d.title,
            root_cause=d.root_cause,
            items=[by_id[e] for e in d.evidence_ids if e in by_id],
            origin="auditor",
        )
        for n, d in enumerate(drafts)
        if any(e in by_id for e in d.evidence_ids)
    ]
    used = {e for c in clusters for e in c.evidence_ids}
    leftovers = [e for e in evidence if e.id not in used]
    return clusters + baseline_clusters(leftovers, start=len(clusters) + 1)


def _score(user_impact: int, reach: int, effort: FixEffort, confidence: Confidence) -> float:
    reach_factor = min(1 + 0.25 * (reach - 1), 3.0)
    return round(
        user_impact * reach_factor * _EFFORT_FACTOR[effort] * _CONFIDENCE_FACTOR[confidence], 3
    )


def finalize_triage(
    draft: TriageDraft | None, clusters: list[IssueCluster], *, top_n: int
) -> list[TriagedIssue]:
    """Apply merges and ratings, compute score and rank, select the top N.

    Clusters the Triage Lead did not rate (or every cluster, when draft is None) get the
    deterministic rating: user_impact from impact, medium effort.
    """
    by_id = {c.id: c for c in clusters}
    merges: dict[str, list[str]] = defaultdict(list)
    merged_away: set[str] = set()
    ratings: dict[str, TriageItem] = {}
    if draft is not None:
        for m in draft.merges:
            if m.cluster_id in by_id and m.into in by_id:
                merges[m.into].append(m.cluster_id)
                merged_away.add(m.cluster_id)
        ratings = {i.cluster_id: i for i in draft.issues if i.cluster_id in by_id}

    rows: list[tuple[float, int, str, TriagedIssue]] = []
    for cluster in clusters:
        if cluster.id in merged_away:
            continue
        group = [cluster, *(by_id[c] for c in merges.get(cluster.id, []))]
        reach = len({p for c in group for p in c.pages})
        confidence = _max_confidence(c.confidence for c in group)
        impact = _max_impact(c.impact for c in group)
        rating = ratings.get(cluster.id)
        user_impact = rating.user_impact if rating else _IMPACT_TO_USER[impact]
        effort: FixEffort = rating.fix_effort if rating else "medium"
        score = _score(user_impact, reach, effort, confidence)
        issue = TriagedIssue(
            cluster_id=cluster.id,
            priority=0,
            user_impact=user_impact,
            reach=reach,
            fix_effort=effort,
            score=score,
            rationale=rating.rationale if rating else "Rated from automated impact (no triage).",
            selected=False,
            merged_cluster_ids=merges.get(cluster.id, []),
            origin="triage_lead" if rating else "baseline",
        )
        rows.append((score, IMPACT_RANK[impact], cluster.id, issue))

    rows.sort(key=lambda r: (-r[0], -r[1], _cluster_num(r[2])))
    return [
        issue.model_copy(update={"priority": rank, "selected": rank <= top_n})
        for rank, (_, _, _, issue) in enumerate(rows, start=1)
    ]


def _cluster_num(cluster_id: str) -> int:
    digits = cluster_id.lstrip("c")
    return int(digits) if digits.isdigit() else 10**6
