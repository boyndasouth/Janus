"""Re-scan comparison: what changed between two scans of the same site, matched by code.

Findings are matched by (page URL, source, rule/kind) and then by element selector, never by
the AI-made issue clusters, whose titles and grouping change between runs. Only pages audited
in both scans are compared; the rest are listed as not compared.

Wording rule (CLAUDE.md honesty rule): a finding missing from the later scan is "no longer
detected", never "fixed". Janus's fixes are proposals; the site changed, or didn't.

Findings that can differ between two runs of an unchanged page are kept apart from the totals:
vision and specialist judgments (an AI decides them), and candidate findings (a specialist may
dismiss them in one run and not the other).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from janus.agents.fixability import JUDGMENT_ONLY
from janus.models.compare import ComparedFinding, ComparedPage, FindingChanges, PageState


@dataclass(frozen=True)
class FindingRow:
    """One stored finding (public.findings), as the comparison needs it."""

    evidence_id: str
    page_url: str
    source: str
    kind: str
    confidence: str
    wcag_sc: list[str] = field(default_factory=list[str])
    impact: str | None = None
    selectors: list[str] = field(default_factory=list[str])
    instances: int = 1


@dataclass(frozen=True)
class PageRow:
    url: str
    status: str
    """audited | not_audited"""


@dataclass(frozen=True)
class Comparison:
    pages_compared: list[str]
    pages_not_compared: list[ComparedPage]
    checked: FindingChanges
    """Findings of the deterministic checks: the same page gives the same result."""
    may_differ: FindingChanges
    """Vision, judgment and candidate findings: they can differ between runs."""


def may_differ(row: FindingRow) -> bool:
    return (
        row.source == "vision"
        or row.kind in JUDGMENT_ONLY
        or ":j" in row.evidence_id
        or row.confidence == "candidate"
    )


Key = tuple[str, str, str]
"""(page URL, source, kind)"""


def _group(rows: Iterable[FindingRow]) -> dict[Key, list[FindingRow]]:
    out: dict[Key, list[FindingRow]] = {}
    for row in rows:
        out.setdefault((row.page_url, row.source, row.kind), []).append(row)
    return out


def _selectors(rows: Sequence[FindingRow]) -> list[str]:
    return list(dict.fromkeys(s for r in rows for s in r.selectors))


def _instances(rows: Sequence[FindingRow]) -> int:
    return sum(max(r.instances, len(r.selectors)) for r in rows)


def _finding(
    key: Key, sample: FindingRow, selectors: list[str], instances: int, *, count_only: bool
) -> ComparedFinding:
    page_url, source, kind = key
    return ComparedFinding(
        page_url=page_url,
        source=source,
        kind=kind,
        wcag_sc=sample.wcag_sc,
        impact=sample.impact,  # pyright: ignore[reportArgumentType]
        selectors=selectors,
        instances=instances,
        count_only=count_only,
    )


def _diff(
    earlier: dict[Key, list[FindingRow]], later: dict[Key, list[FindingRow]]
) -> FindingChanges:
    changes = FindingChanges()
    for key in sorted(earlier.keys() | later.keys()):
        a, b = earlier.get(key, []), later.get(key, [])
        sample = (a or b)[0]
        sel_a, sel_b = _selectors(a), _selectors(b)
        n_a, n_b = _instances(a), _instances(b)
        # Element by element when both lists are complete; by count when either was truncated
        # or names no element (e.g. a missing landmark).
        exact = (
            n_a == len(sel_a)
            and n_b == len(sel_b)
            and bool(sel_a or not a)
            and bool(sel_b or not b)
        )
        if exact:
            gone = [s for s in sel_a if s not in sel_b]
            new = [s for s in sel_b if s not in sel_a]
            kept = [s for s in sel_b if s in sel_a]
            parts = [(gone, len(gone)), (new, len(new)), (kept, len(kept))]
        else:
            same = min(n_a, n_b)
            parts = [
                ([s for s in sel_a if s not in sel_b], n_a - same),
                ([s for s in sel_b if s not in sel_a], n_b - same),
                ([s for s in sel_b if s in sel_a], same),
            ]
        targets = (changes.no_longer_detected, changes.new, changes.still_detected)
        for (selectors, count), target in zip(parts, targets, strict=True):
            if count > 0:
                target.append(_finding(key, sample, selectors, count, count_only=not exact))
    changes.counts.no_longer_detected = sum(f.instances for f in changes.no_longer_detected)
    changes.counts.new = sum(f.instances for f in changes.new)
    changes.counts.still_detected = sum(f.instances for f in changes.still_detected)
    for items in (changes.no_longer_detected, changes.new, changes.still_detected):
        items.sort(key=lambda f: (f.wcag_sc or ["~"], f.kind, f.page_url))
    return changes


def _page_state(status: str | None) -> PageState:
    if status is None:
        return "absent"
    return "audited" if status == "audited" else "not_audited"


def compare_scans(
    earlier_pages: Sequence[PageRow],
    later_pages: Sequence[PageRow],
    earlier: Sequence[FindingRow],
    later: Sequence[FindingRow],
) -> Comparison:
    """Compare `later` against `earlier` on the pages both audited."""
    status_a = {p.url: p.status for p in earlier_pages}
    status_b = {p.url: p.status for p in later_pages}
    urls = list(dict.fromkeys([*status_a, *status_b]))
    compared = [u for u in urls if status_a.get(u) == "audited" and status_b.get(u) == "audited"]
    not_compared = [
        ComparedPage(
            url=u, earlier=_page_state(status_a.get(u)), later=_page_state(status_b.get(u))
        )
        for u in urls
        if u not in compared
    ]
    keep = set(compared)

    def split(rows: Sequence[FindingRow], differ: bool) -> dict[Key, list[FindingRow]]:
        return _group(r for r in rows if r.page_url in keep and may_differ(r) == differ)

    return Comparison(
        pages_compared=compared,
        pages_not_compared=not_compared,
        checked=_diff(split(earlier, False), split(later, False)),
        may_differ=_diff(split(earlier, True), split(later, True)),
    )
