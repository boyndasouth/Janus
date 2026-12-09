"""Scan persistence (core/persist.py): mappings, failure handling, evidence upload, and
idempotent snapshots against the real migrations (db-marked tests use the compose test-db)."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, cast

import pytest

from janus.agents.report import deterministic_report
from janus.core.db import create_scan
from janus.core.persist import (
    NullRecorder,
    PostgresRecorder,
    axe_violation_count,
    cluster_detail,
    cluster_status,
    evidence_object_path,
    finding_rows,
    proposal_html,
)
from janus.models.remediation import AppliedEdit, Attempt, RemediationItem, Verification
from janus.models.scan import ScanState
from tests.test_report import button_id, label_id, scan_state

# ---- pure mappings ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("verified", "fixed_verified"),
        ("needs_human", "needs_human"),
        ("rejected", "needs_human"),
        ("not_attempted", "not_attempted"),
        ("pending", "not_attempted"),
        ("partly_fixed", "partly_fixed"),
    ],
)
def test_cluster_status_from_remediation(status: str, expected: str) -> None:
    item = RemediationItem(cluster_id="c1", status=status)  # pyright: ignore[reportArgumentType]
    assert cluster_status(None, item) == expected


def test_cluster_detail_keeps_findings_for_the_api() -> None:
    from janus.models.remediation import FindingOutcome
    from janus.routes.scans import _cluster  # pyright: ignore[reportPrivateUsage]

    state = scan_state()
    cluster = state.clusters[0]
    found = FindingOutcome(
        evidence_id="axe:p0:label", kind="label", page_index=0, status="verified", reason="ok"
    )
    item = RemediationItem(
        cluster_id=cluster.id, status="partly_fixed", reason="r", findings=[found]
    )
    detail = cluster_detail(cluster, None, item)
    assert detail["remediation"]["findings"][0]["status"] == "verified"
    row: dict[str, Any] = {
        "detail": detail,
        "ref": cluster.id,
        "title": cluster.title,
        "wcag_sc": [],
        "impact": None,
        "source_agent": "axe",
        "page_count": 1,
        "selectors": [],
        "priority": None,
        "status": "partly_fixed",
        "fixes": [],
    }
    out = _cluster(row, {})
    assert out.status == "partly_fixed"
    assert [(f.kind, f.status, f.reason) for f in out.findings] == [("label", "verified", "ok")]


def test_cluster_status_without_remediation() -> None:
    state = scan_state()
    selected = next(t for t in state.triaged if t.selected)
    unselected = next(t for t in state.triaged if not t.selected)
    assert cluster_status(selected, None) == "not_attempted"
    assert cluster_status(unselected, None) == "open"
    assert cluster_status(None, None) == "open"


def test_axe_violation_count_counts_wcag_axe_rules() -> None:
    page = scan_state().pages[0]
    assert axe_violation_count(page) == 3
    bp = page.evidence[0].model_copy(update={"confidence": "best_practice"})
    assert axe_violation_count(page.model_copy(update={"evidence": [bp]})) == 0


def test_finding_rows_normalize_the_page_url_and_name_the_cluster() -> None:
    state = scan_state(scan_id="s1")
    page = state.pages[0]
    first = page.evidence[0].model_copy(update={"page_url": "HTTPS://Example.gov/index.html#top"})
    state = state.model_copy(
        update={"pages": [page.model_copy(update={"evidence": [first]}), *state.pages[1:]]}
    )
    [row] = finding_rows(state)
    assert row[1] == first.id and row[3] == "https://example.gov/"
    owner = next((c.id for c in state.clusters if first.id in c.evidence_ids), None)
    assert row[-1] == owner


def test_evidence_object_path_is_scan_scoped() -> None:
    assert evidence_object_path("s1", "evidence/s1/c1-a1-p0-before.png") == "s1/c1-a1-p0-before.png"


def test_proposal_html_prefers_what_was_applied() -> None:
    attempt = next(iter(scan_state().remediation.values())).attempts[0]
    assert proposal_html(attempt) == (
        '<input id="email">',
        '<label>Email <input id="email"></label>',
    )
    assert attempt.verification is not None
    applied = attempt.verification.model_copy(
        update={
            "applied": [
                AppliedEdit(
                    page_index=0, selector="#email", new_selector="#email",
                    before_html='<input id="email" type="email">',
                    after_html='<input id="email" type="email" aria-label="Email">',
                )
            ]
        }
    )  # fmt: skip
    assert proposal_html(Attempt(proposal=attempt.proposal, verification=applied)) == (
        '<input id="email" type="email">',
        '<input id="email" type="email" aria-label="Email">',
    )


# ---- recorder behaviour (no database) ------------------------------------------------------


class BrokenPool:
    def acquire(self) -> Any:
        raise OSError("connection refused")


async def test_recorder_failures_are_logged_and_emitted_not_raised() -> None:
    events: list[tuple[str, str, dict[str, Any] | None]] = []

    async def emit(scan_id: str, type: str, agent: str, payload: dict[str, Any] | None) -> None:
        events.append((scan_id, type, payload))

    recorder = PostgresRecorder(cast(Any, BrokenPool()), emit=emit)
    await recorder.sync(scan_state(), "triage")
    assert recorder.failures == 1
    [(scan_id, type_, payload)] = events
    assert (scan_id, type_) == ("s1", "persist.failed")
    assert payload is not None and payload["stage"] == "triage"
    assert payload["code"] == "persist_failed"
    assert "connection refused" not in str(payload) and "Error" not in str(payload)


async def test_null_recorder_is_a_no_op() -> None:
    await NullRecorder().sync(ScanState(), "plan")


class _Store:
    def __init__(self) -> None:
        self.uploads: list[tuple[str, str]] = []

    async def upload(self, object_path: str, local_path: Path) -> None:
        self.uploads.append((object_path, local_path.name))


def _with_evidence(state: ScanState, files: list[Path]) -> ScanState:
    label = label_id(state)
    item = state.remediation[label]
    attempt = item.attempts[0]
    assert attempt.verification is not None
    verification = attempt.verification.model_copy(update={"evidence": [str(f) for f in files]})
    attempts = [Attempt(proposal=attempt.proposal, verification=verification)]
    remediation = state.remediation | {label: item.model_copy(update={"attempts": attempts})}
    return state.model_copy(update={"remediation": remediation})


async def test_evidence_is_uploaded_once(tmp_path: Path) -> None:
    before, after = tmp_path / "c1-a2-p0-before.png", tmp_path / "c1-a2-p0-after.png"
    before.write_bytes(b"png")
    after.write_bytes(b"png")
    missing = tmp_path / "gone.png"
    state = _with_evidence(scan_state(), [before, after, missing])
    store = _Store()
    recorder = PostgresRecorder(cast(Any, BrokenPool()), store=store)
    await recorder.sync(state, "verify_fixes")
    await recorder.sync(state, "final")
    assert store.uploads == [
        ("s1/c1-a2-p0-before.png", "c1-a2-p0-before.png"),
        ("s1/c1-a2-p0-after.png", "c1-a2-p0-after.png"),
    ]


# ---- snapshots against the real schema -------------------------------------------------


async def _rows(pool: Any, sql: str, *args: Any) -> list[dict[str, Any]]:
    return [dict(r) for r in await pool.fetch(sql, *args)]


@pytest.mark.db
async def test_snapshot_is_idempotent_and_complete(db_pool: Any, tmp_path: Path) -> None:
    scan_id = str(uuid.uuid4())
    await create_scan(db_pool, scan_id=scan_id, start_url="https://example.gov/", page_budget=2)
    shot = tmp_path / "x-before.png"
    shot.write_bytes(b"png")
    state = _with_evidence(scan_state(scan_id=scan_id), [shot])
    state = state.model_copy(update={"report": deterministic_report(state), "critic_passes": 1})
    recorder = PostgresRecorder(db_pool)

    await recorder.sync(state, "honesty_check")
    await recorder.sync(state, "final")  # same snapshot again: no duplicates
    assert recorder.failures == 0

    pages = await _rows(
        db_pool,
        "select page_index, status, axe_violation_count, not_audited_reason from public.pages"
        " where scan_id = $1::uuid order by page_index",
        scan_id,
    )
    assert [(p["page_index"], p["status"]) for p in pages] == [(0, "audited"), (1, "not_audited")]
    assert pages[0]["axe_violation_count"] == 3 and pages[1]["not_audited_reason"]

    clusters = {
        r["ref"]: r
        for r in await _rows(
            db_pool,
            "select ref, status, wcag_sc, priority, detail from public.issue_clusters"
            " where scan_id = $1::uuid",
            scan_id,
        )
    }
    assert set(clusters) == {c.id for c in state.clusters}
    assert clusters[label_id(state)]["status"] == "fixed_verified"
    assert clusters[button_id(state)]["status"] == "needs_human"
    assert clusters[label_id(state)]["wcag_sc"] == ["4.1.2"]
    assert '"remediation"' in clusters[label_id(state)]["detail"]

    [fix] = await _rows(
        db_pool,
        "select p.ref, p.attempt, p.patch_type, p.after_html, v.status, v.violations_before,"
        "       v.violations_after, v.evidence_url, v.evidence"
        "  from public.fix_proposals p join public.verifications v on v.proposal_id = p.id"
        "  join public.issue_clusters c on c.id = p.cluster_id where c.scan_id = $1::uuid",
        scan_id,
    )
    assert fix["ref"] == f"{label_id(state)}-a2" and fix["attempt"] == 2
    assert (fix["status"], fix["violations_before"], fix["violations_after"]) == ("verified", 1, 0)
    assert fix["evidence_url"] == f"{scan_id}/x-before.png"

    findings = await _rows(
        db_pool,
        "select evidence_id, page_url, source, kind, selectors, cluster_ref from public.findings"
        " where scan_id = $1::uuid order by evidence_id",
        scan_id,
    )
    evidence = sorted((e for p in state.pages for e in p.evidence), key=lambda e: e.id)
    assert [f["evidence_id"] for f in findings] == [e.id for e in evidence]
    by_id = {f["evidence_id"]: f for f in findings}
    for cluster in state.clusters:
        for eid in cluster.evidence_ids:
            assert by_id[eid]["cluster_ref"] == cluster.id

    [report] = await _rows(
        db_pool, "select critic_passes from public.reports where scan_id = $1::uuid", scan_id
    )
    assert report["critic_passes"] == 1
    [scan] = await _rows(
        db_pool,
        "select score_before, score_after, findings_recorded from public.scans where id = $1::uuid",
        scan_id,
    )
    assert (scan["score_before"], scan["score_after"]) == (54, 81)
    assert scan["findings_recorded"]

    # A cluster merged away later disappears from the snapshot (with its proposals).
    kept = [c for c in state.clusters if c.id != label_id(state)]
    smaller = state.model_copy(update={"clusters": kept})
    await recorder.sync(smaller, "final")
    refs = await _rows(
        db_pool, "select ref from public.issue_clusters where scan_id = $1::uuid", scan_id
    )
    assert {r["ref"] for r in refs} == {c.id for c in kept}
    assert not await _rows(
        db_pool,
        "select 1 from public.fix_proposals p join public.issue_clusters c on c.id = p.cluster_id"
        " where c.scan_id = $1::uuid",
        scan_id,
    )


@pytest.mark.db
async def test_verification_status_changes_are_updated(db_pool: Any) -> None:
    scan_id = str(uuid.uuid4())
    await create_scan(db_pool, scan_id=scan_id, start_url="https://example.gov/", page_budget=2)
    state = scan_state(scan_id=scan_id)
    recorder = PostgresRecorder(db_pool)
    await recorder.sync(state, "verify_fixes")
    label = label_id(state)
    item = state.remediation[label]
    attempt = item.attempts[0]
    downgraded = Verification(
        status="needs_human", reason="verified alone, but the combined re-audit failed",
        violations_before=1, violations_after=1,
    )  # fmt: skip
    changed = item.model_copy(
        update={
            "status": "needs_human",
            "attempts": [Attempt(proposal=attempt.proposal, verification=downgraded)],
        }
    )
    state = state.model_copy(update={"remediation": state.remediation | {label: changed}})
    await recorder.sync(state, "final_audit")
    [row] = await _rows(
        db_pool,
        "select c.status as cluster, v.status as verification, v.reason"
        "  from public.issue_clusters c join public.fix_proposals p on p.cluster_id = c.id"
        "  join public.verifications v on v.proposal_id = p.id"
        " where c.scan_id = $1::uuid and c.ref = $2",
        scan_id,
        label,
    )
    assert (row["cluster"], row["verification"]) == ("needs_human", "needs_human")
    assert "combined" in row["reason"]
