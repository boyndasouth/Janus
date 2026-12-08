"""Plain helpers for the remediation steps of ScanFlow (no I/O)."""

from __future__ import annotations

from janus.agents.fixability import allowed_alt, check_for
from janus.models.agents import IssueCluster, TriagedIssue
from janus.models.evidence import EvidenceItem
from janus.models.remediation import (
    ClusterAfter,
    FindingOutcome,
    FindingStatus,
    RemediationItem,
)
from janus.models.scan import PageResult
from janus.tools.verify import FixOnPage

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


# Worst first: a group of findings takes the worst outcome among them.
FINDING_ORDER: tuple[FindingStatus, ...] = ("rejected", "needs_human", "not_attempted", "verified")


def worst(statuses: list[FindingStatus]) -> FindingStatus:
    return min(statuses, key=FINDING_ORDER.index)


def outcome_of(item: RemediationItem, evidence: dict[str, EvidenceItem]) -> list[FindingOutcome]:
    """The outcome of every finding of an issue: the targeted ones from the last verification
    (or the issue's own status when there is none), the untargeted ones from planning."""
    verification = item.last.verification if item.last else None
    checked = {f.evidence_id: f for f in verification.findings} if verification else {}
    targeted: list[FindingOutcome] = []
    for eid in item.evidence_ids:
        e = evidence.get(eid)
        if e is None:
            continue
        if eid in checked:
            found = checked[eid]
            if found.status == "verified" and item.combined_ok is False:
                found = found.model_copy(
                    update={"status": "needs_human", "reason": item.reason or ""}
                )
        else:
            status: FindingStatus
            if verification is not None:
                status, why = "needs_human", "not re-checked on its page"
            elif item.status in ("pending", "not_attempted"):
                status, why = "not_attempted", item.reason or ""
            else:
                status, why = "needs_human", item.reason or ""
            found = FindingOutcome(
                evidence_id=eid, kind=e.kind, page_index=e.page_index, status=status, reason=why
            )
        targeted.append(found)
    out = list(targeted)
    for left in item.untargeted:
        same = [f for f in targeted if left.covered_by and f.kind in left.covered_by]
        if same:
            status = worst([f.status for f in same])
            left = left.model_copy(
                update={
                    "status": status,
                    "reason": f"same problem as the axe {', '.join(left.covered_by)} finding "
                    f"({status.replace('_', ' ')})",
                }
            )
        out.append(left)
    return out


def open_findings(item: RemediationItem) -> list[FindingOutcome]:
    """Findings that a fix left as they were: no fix targets them and they don't duplicate an
    axe finding of the same issue."""
    return [f for f in item.untargeted if not f.covered_by]
