"""Persist a scan's results while it runs (SPEC §7): pages, issue clusters, fix proposals,
verifications, the report, scores, and every finding (for re-scan comparison).

`PostgresRecorder.sync(state, stage)` writes an idempotent snapshot of `ScanState` in one
transaction. Rows are keyed by the flow's own ids (`ref`), so the same call can run after every
flow step and once more at the end to repair any write that failed in between. Failures are
logged and emitted as `persist.failed`, never fatal: a lost progress write must not fail an
otherwise good scan (the same rule as the scan_events sink).

Evidence screenshots are uploaded through an `EvidenceStore` before the rows that reference them
are written; rows store object paths (`<scan_id>/<file>`), and the API signs them on read.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal, Protocol, cast

import asyncpg  # pyright: ignore[reportMissingTypeStubs]
import httpx

from janus.core.failures import PERSIST_FAILED_MESSAGE
from janus.core.storage import StorageError
from janus.models.agents import IssueCluster, TriagedIssue
from janus.models.remediation import Attempt, RemediationItem
from janus.models.scan import PageResult, ScanState
from janus.tools.crawl import normalize_url

log = logging.getLogger(__name__)

ClusterStatus = Literal["open", "fixed_verified", "partly_fixed", "needs_human", "not_attempted"]
Conn = Any
"""An asyncpg connection or pool connection proxy (asyncpg ships no usable stubs)."""
PersistEmit = Callable[[str, str, str, dict[str, Any] | None], Awaitable[object]]


class EvidenceStore(Protocol):
    async def upload(self, object_path: str, local_path: Path) -> None: ...


class ScanRecorder(Protocol):
    async def sync(self, state: ScanState, stage: str) -> None: ...


class NullRecorder:
    """No database: nothing is persisted (CLI without DATABASE_URL, unit tests)."""

    async def sync(self, state: ScanState, stage: str) -> None:
        return None


# ---- mappings (pure) -------------------------------------------------------------------


def cluster_status(triaged: TriagedIssue | None, item: RemediationItem | None) -> ClusterStatus:
    """DB status for a cluster: what happened to it by the end of remediation."""
    if item is not None:
        if item.status == "verified":
            return "fixed_verified"
        if item.status == "partly_fixed":
            return "partly_fixed"
        if item.status in ("needs_human", "rejected"):
            return "needs_human"
        return "not_attempted"
    if triaged is not None and triaged.selected:
        return "not_attempted"
    return "open"


def axe_violation_count(page: PageResult) -> int:
    """axe rules that failed on the page as WCAG violations (the length of axe's `violations`
    for WCAG rules; best-practice and candidate findings are not counted)."""
    return sum(1 for e in page.evidence if e.source == "axe" and e.confidence == "violation")


def evidence_object_path(scan_id: str, local: str) -> str:
    """Storage object key for a local screenshot path: `<scan_id>/<file name>`."""
    return f"{scan_id}/{Path(local).name}"


def proposal_html(attempt: Attempt) -> tuple[str | None, str | None]:
    """Before/after HTML for the diff view: what the Verifier actually applied when it ran,
    otherwise the first proposed edit. The full edit list is stored in `edits`."""
    verification = attempt.verification
    if verification is not None and verification.applied:
        first = verification.applied[0]
        return first.before_html, first.after_html
    edits = attempt.proposal.edits
    if not edits:
        return None, None
    return edits[0].before_html, edits[0].after_html


def _json(value: Any) -> str:
    return json.dumps(value, default=str)


def cluster_detail(
    cluster: IssueCluster, triaged: TriagedIssue | None, item: RemediationItem | None
) -> dict[str, Any]:
    detail: dict[str, Any] = {"cluster": cluster.model_dump(mode="json")}
    if triaged is not None:
        detail["triage"] = triaged.model_dump(mode="json")
    if item is not None:
        detail["remediation"] = item.model_dump(
            mode="json",
            include={
                "status",
                "reason",
                "kinds",
                "human_kinds",
                "patch_types",
                "targets",
                "routed_without_ai",
                "combined_ok",
                "findings",
            },
        )
    return detail


# ---- Postgres ------------------------------------------------------------------------------

_PERSIST_ERRORS: tuple[type[Exception], ...] = (
    asyncpg.PostgresError,
    asyncpg.InterfaceError,
    OSError,
    TimeoutError,
    httpx.HTTPError,
    StorageError,
)


class PostgresRecorder:
    def __init__(
        self,
        pool: asyncpg.Pool,
        *,
        store: EvidenceStore | None = None,
        emit: PersistEmit | None = None,
    ) -> None:
        self._pool = pool
        self._store = store
        self._emit = emit
        self._uploaded: set[str] = set()
        self.failures = 0

    async def sync(self, state: ScanState, stage: str) -> None:
        try:
            await self._upload_evidence(state)
            async with self._pool.acquire() as conn, conn.transaction():  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
                await write_snapshot(cast(Conn, conn), state)
        except _PERSIST_ERRORS as exc:
            self.failures += 1
            log.warning("persist failed at %s", stage, exc_info=exc)
            if self._emit is not None:
                await self._emit(
                    state.scan_id,
                    "persist.failed",
                    "flow",
                    {"stage": stage, "code": "persist_failed", "message": PERSIST_FAILED_MESSAGE},
                )

    async def _upload_evidence(self, state: ScanState) -> None:
        if self._store is None:
            return
        for item in state.remediation.values():
            for attempt in item.attempts:
                if attempt.verification is None:
                    continue
                for local in attempt.verification.evidence:
                    if local in self._uploaded or not await asyncio.to_thread(Path(local).is_file):
                        continue
                    await self._store.upload(
                        evidence_object_path(state.scan_id, local), Path(local)
                    )
                    self._uploaded.add(local)


async def write_snapshot(conn: Conn, state: ScanState) -> None:
    """Upsert everything `state` knows so far. Call inside a transaction."""
    scan_id = state.scan_id
    for page in state.pages:
        await conn.execute(
            """
            insert into public.pages (scan_id, page_index, url, template_guess,
                                      axe_violation_count, status, not_audited_reason)
            values ($1::uuid, $2, $3, $4, $5, $6, $7)
            on conflict (scan_id, page_index) do update
               set url = excluded.url, template_guess = excluded.template_guess,
                   axe_violation_count = excluded.axe_violation_count,
                   status = excluded.status, not_audited_reason = excluded.not_audited_reason
            """,
            scan_id,
            page.page_index,
            page.url,
            page.template_guess or None,
            axe_violation_count(page),
            page.status,
            page.not_audited_reason,
        )

    await _write_findings(conn, state)

    triaged = {t.cluster_id: t for t in state.triaged}
    refs = [c.id for c in state.clusters]
    # Clusters merged away or renumbered since the last snapshot (cascades to their proposals).
    await conn.execute(
        """
        delete from public.issue_clusters
         where scan_id = $1::uuid and not (ref = any($2::text[]))
        """,
        scan_id,
        refs,
    )
    cluster_ids: dict[str, str] = {}
    for cluster in state.clusters:
        t = triaged.get(cluster.id)
        item = state.remediation.get(cluster.id)
        row_id: str = await conn.fetchval(
            """
            insert into public.issue_clusters (scan_id, ref, title, wcag_sc, impact, source_agent,
                                               page_count, selectors, priority, status, detail)
            values ($1::uuid, $2, $3, $4::text[], $5, $6, $7, $8::jsonb, $9, $10, $11::jsonb)
            on conflict (scan_id, ref) do update
               set title = excluded.title, wcag_sc = excluded.wcag_sc, impact = excluded.impact,
                   source_agent = excluded.source_agent, page_count = excluded.page_count,
                   selectors = excluded.selectors, priority = excluded.priority,
                   status = excluded.status, detail = excluded.detail
            returning id::text
            """,
            scan_id,
            cluster.id,
            cluster.title,
            cluster.wcag_sc,
            cluster.impact,
            ", ".join(cluster.source_agents),
            cluster.page_count,
            _json(cluster.selectors),
            t.priority if t is not None else None,
            cluster_status(t, item),
            _json(cluster_detail(cluster, t, item)),
        )
        cluster_ids[cluster.id] = row_id

    for ref, item in state.remediation.items():
        cluster_row = cluster_ids.get(ref)
        if cluster_row is None:
            continue
        for attempt in item.attempts:
            await _write_attempt(conn, scan_id, cluster_row, attempt)

    if state.report is not None:
        await conn.execute(
            """
            insert into public.reports (scan_id, body, critic_passes)
            values ($1::uuid, $2::jsonb, $3)
            on conflict (scan_id) do update
               set body = excluded.body, critic_passes = excluded.critic_passes
            """,
            scan_id,
            state.report.model_dump_json(),
            state.critic_passes,
        )

    await conn.execute(
        """
        update public.scans
           set score_before = $2, score_after = $3, tokens_used = $4, findings_recorded = true
         where id = $1::uuid
        """,
        scan_id,
        state.score_before,
        state.score_after,
        state.tokens_used,
    )


def finding_rows(state: ScanState) -> list[tuple[Any, ...]]:
    """One row per detected finding (re-scan comparison): its page URL normalized, and the
    cluster it was grouped into."""
    cluster_of = {eid: c.id for c in state.clusters for eid in c.evidence_ids}
    return [
        (
            state.scan_id,
            e.id,
            e.page_index,
            normalize_url(e.page_url) or e.page_url,
            e.source,
            e.kind,
            e.confidence,
            e.wcag_sc,
            e.impact,
            _json(e.selectors),
            e.instances,
            cluster_of.get(e.id),
        )
        for page in state.pages
        for e in page.evidence
    ]


async def _write_findings(conn: Conn, state: ScanState) -> None:
    rows = finding_rows(state)
    await conn.execute(
        """
        delete from public.findings
         where scan_id = $1::uuid and not (evidence_id = any($2::text[]))
        """,
        state.scan_id,
        [r[1] for r in rows],
    )
    if not rows:
        return
    await conn.executemany(
        """
        insert into public.findings (scan_id, evidence_id, page_index, page_url, source, kind,
                                     confidence, wcag_sc, impact, selectors, instances,
                                     cluster_ref)
        values ($1::uuid, $2, $3, $4, $5, $6, $7, $8::text[], $9, $10::jsonb, $11, $12)
        on conflict (scan_id, evidence_id) do update
           set page_index = excluded.page_index, page_url = excluded.page_url,
               source = excluded.source, kind = excluded.kind,
               confidence = excluded.confidence, wcag_sc = excluded.wcag_sc,
               impact = excluded.impact, selectors = excluded.selectors,
               instances = excluded.instances, cluster_ref = excluded.cluster_ref
        """,
        rows,
    )


async def _write_attempt(conn: Conn, scan_id: str, cluster_row: str, attempt: Attempt) -> None:
    proposal = attempt.proposal
    before_html, after_html = proposal_html(attempt)
    proposal_row: str = await conn.fetchval(
        """
        insert into public.fix_proposals (cluster_id, ref, attempt, patch_type, before_html,
                                          after_html, css, rationale, edits, wcag_sc)
        values ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9::jsonb, $10::text[])
        on conflict (cluster_id, attempt) do update
           set ref = excluded.ref, patch_type = excluded.patch_type,
               before_html = excluded.before_html, after_html = excluded.after_html,
               css = excluded.css, rationale = excluded.rationale, edits = excluded.edits,
               wcag_sc = excluded.wcag_sc
        returning id::text
        """,
        cluster_row,
        proposal.id,
        proposal.attempt,
        proposal.patch_type,
        before_html,
        after_html,
        proposal.css,
        proposal.rationale,
        _json([e.model_dump(mode="json") for e in proposal.edits]),
        proposal.wcag_sc,
    )
    verification = attempt.verification
    if verification is None:
        return
    evidence = [evidence_object_path(scan_id, p) for p in verification.evidence]
    await conn.execute(
        """
        insert into public.verifications (proposal_id, status, violations_before,
                                          violations_after, new_violations, evidence_url,
                                          reason, checks, warnings, evidence)
        values ($1::uuid, $2, $3, $4, $5::jsonb, $6, $7, $8::jsonb, $9::jsonb, $10::jsonb)
        on conflict (proposal_id) do update
           set status = excluded.status, violations_before = excluded.violations_before,
               violations_after = excluded.violations_after,
               new_violations = excluded.new_violations, evidence_url = excluded.evidence_url,
               reason = excluded.reason, checks = excluded.checks,
               warnings = excluded.warnings, evidence = excluded.evidence
        """,
        proposal_row,
        verification.status,
        verification.violations_before,
        verification.violations_after,
        _json([v.model_dump(mode="json") for v in verification.new_violations]),
        evidence[0] if evidence else None,
        verification.reason,
        _json([c.model_dump(mode="json") for c in verification.checks]),
        _json(verification.warnings),
        _json(evidence),
    )
