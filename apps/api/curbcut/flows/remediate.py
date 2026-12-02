"""Plain helpers for the remediation steps of ScanFlow (no I/O)."""

from __future__ import annotations

from curbcut.agents.fixability import allowed_alt, check_for
from curbcut.models.agents import IssueCluster, TriagedIssue
from curbcut.models.evidence import EvidenceItem
from curbcut.models.remediation import ClusterAfter, RemediationItem
from curbcut.models.scan import PageResult
from curbcut.tools.verify import FixOnPage

SOFT_CHECKS = frozenset({"vision", "judgment"})


def alt_values(pages: list[PageResult]) -> dict[tuple[int, str], str]:
    """(page, image selector) -> the alt text a fix may use (from the Vision Inspector)."""
    out: dict[tuple[int, str], str] = {}
    for page in pages:
        for j in page.image_judgments:
            alt = allowed_alt(j.verdict, j.suggested_alt)
            if alt is not None:
                out[(page.page_index, j.selector)] = alt
    return out


def with_merged(by_id: dict[str, IssueCluster], triaged: TriagedIssue) -> IssueCluster:
    """The cluster plus the evidence of clusters the Triage Lead merged into it."""
    cluster = by_id[triaged.cluster_id]
    extra = [
        e
        for m in triaged.merged_cluster_ids
        if m in by_id
        for e in by_id[m].evidence_ids
        if e not in cluster.evidence_ids
    ]
    return cluster.model_copy(update={"evidence_ids": cluster.evidence_ids + extra})


def fix_pages(item: RemediationItem) -> set[int]:
    """Pages the item's latest proposal changes."""
    pages = {t.page_index for t in item.targets}
    if item.last is not None:
        pages |= {e.page_index for e in item.last.proposal.edits}
    return pages


def fix_on_page(item: RemediationItem, page: int, evidence: dict[str, EvidenceItem]) -> FixOnPage:
    if item.last is None:
        raise ValueError(f"{item.cluster_id} has no proposal")
    proposal = item.last.proposal
    edits = [e for e in proposal.edits if e.page_index == page]
    selectors = [t.selector for t in item.targets if t.page_index == page]
    selectors += [e.selector for e in edits if e.selector not in selectors]
    checks = {
        check_for(evidence[e])
        for e in item.evidence_ids
        if e in evidence and evidence[e].page_index == page
    }
    return FixOnPage(
        cluster_id=item.cluster_id,
        edits=edits,
        css=proposal.css,
        checks=checks - SOFT_CHECKS,
        selectors=selectors,
    )


def cluster_counts(
    clusters: list[IssueCluster],
    pages: list[PageResult],
    after: dict[int, list[EvidenceItem]],
) -> dict[str, ClusterAfter]:
    """Per cluster, on the re-audited pages: affected elements at detection vs with every
    verified fix applied (matched by finding source and kind)."""
    evidence = {e.id: e for p in pages for e in p.evidence}
    out: dict[str, ClusterAfter] = {}
    for cluster in clusters:
        before = 0
        now = 0
        for n, found in after.items():
            mine = [
                evidence[e]
                for e in cluster.evidence_ids
                if e in evidence and evidence[e].page_index == n
            ]
            if not mine:
                continue
            kinds = {(e.source, e.kind) for e in mine}
            before += sum(e.instances for e in mine)
            now += sum(e.instances for e in found if (e.source, e.kind) in kinds)
        if before:
            out[cluster.id] = ClusterAfter(before=before, after=now)
    return out
