"""Evidence building, clustering and triage: computed fields and the deterministic baseline."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
import pytest_asyncio
from playwright.async_api import Browser

from curbcut.agents.clustering import (
    baseline_clusters,
    build_cluster,
    finalize_clusters,
    finalize_triage,
)
from curbcut.agents.evidence import (
    digest,
    dismissed_ids,
    from_aria,
    from_axe,
    from_judgments,
    from_keyboard,
    from_vision,
)
from curbcut.core.config import Settings
from curbcut.models.agents import (
    ClusterDraft,
    JudgmentFinding,
    Merge,
    SpecialistFinding,
    TriageDraft,
    TriageItem,
    VisionReview,
)
from curbcut.models.axe import AxeFinding, AxeNode, AxeResult
from curbcut.models.evidence import EvidenceItem
from curbcut.models.keyboard import BBox
from curbcut.models.vision import CapturedImage, ImageCapture, ImageInfo
from curbcut.tools.aria import aria_snapshot
from curbcut.tools.axe import run_axe
from curbcut.tools.browser import open_page
from curbcut.tools.keyboard import keyboard_walk
from tests.expected import DETERMINISTIC, ExpectedIssue, load_expected


def _ev(eid: str, **over: Any) -> EvidenceItem:
    base: dict[str, Any] = {
        "id": eid,
        "source": "axe",
        "page_index": 0,
        "page_url": "https://a.gov/",
        "kind": "image-alt",
        "wcag_sc": ["1.1.1"],
        "confidence": "violation",
        "impact": "critical",
        "selectors": ["#img"],
        "instances": 1,
        "detail": "Images must have alternate text",
    }
    return EvidenceItem(**(base | over))


# ---- evidence --------------------------------------------------------------------------


def test_from_axe_violations_review_and_best_practice() -> None:
    def finding(rule: str, **over: Any) -> AxeFinding:
        base: dict[str, Any] = {
            "rule_id": rule,
            "impact": "serious",
            "wcag_sc": ["1.4.3"],
            "tags": [],
            "best_practice": False,
            "help": f"help {rule}",
            "help_url": "https://dequeuniversity.com/x",
            "nodes": [AxeNode(target=[f"#n{i}"], html="<p>") for i in range(12)],
        }
        return AxeFinding(**(base | over))

    result = AxeResult(
        url="https://a.gov/",
        axe_version="4.14.1",
        violations=[
            finding("color-contrast"),
            finding("region", impact=None, wcag_sc=[], best_practice=True),
        ],
        incomplete=[finding("color-contrast")],
        passes_count=1,
        inapplicable_count=0,
        ran_at=datetime.now(UTC),
    )
    items = {i.id: i for i in from_axe(2, result)}
    assert set(items) == {
        "axe:p2:color-contrast",
        "axe:p2:region",
        "axe:p2:color-contrast:review",
    }
    v = items["axe:p2:color-contrast"]
    assert v.confidence == "violation" and v.instances == 12 and len(v.selectors) == 10
    assert items["axe:p2:region"].confidence == "best_practice"
    assert items["axe:p2:region"].impact == "moderate"  # axe gave none
    review = items["axe:p2:color-contrast:review"]
    assert review.confidence == "candidate" and review.detail.startswith("Needs review")


def _capture() -> ImageCapture:
    def info(sel: str, alt: str | None) -> ImageInfo:
        return ImageInfo(
            selector=sel,
            kind="img",
            src="/x.png",
            alt=alt,
            accessible_name=alt or "",
            decorative=False,
            in_link=False,
            visible=True,
            bbox=BBox(x=0, y=0, width=10, height=10),
            alt_flags=[],
        )

    captured = [
        CapturedImage(info=info("#lake", "IMG_2041.jpg"), png=b"x", width=10, height=10),
        CapturedImage(info=info("#kayak", "Red kayak"), png=b"x", width=10, height=10),
    ]
    return ImageCapture(
        url="https://a.gov/", images=[c.info for c in captured], captured=captured, not_captured=[]
    )


def test_from_vision_maps_verdicts_to_fixed_sc() -> None:
    review = VisionReview.model_validate(
        {
            "images": [
                {
                    "selector": "#lake",
                    "verdict": "not_descriptive",
                    "description": "A lake at dawn.",
                    "suggested_alt": "Calm lake at dawn",
                    "rationale": "The alt is a file name.",
                },
                {
                    "selector": "#kayak",
                    "verdict": "ok",
                    "description": "A kayak.",
                    "rationale": "Accurate.",
                },
            ]
        }
    )
    items = from_vision(1, _capture(), review)
    assert len(items) == 1
    item = items[0]
    assert item.id == "vis:p1:0" and item.kind == "alt_not_descriptive"
    assert item.wcag_sc == ["1.1.1"] and item.confidence == "candidate"
    assert 'Current alt: "IMG_2041.jpg"' in item.detail and "Calm lake at dawn" in item.detail


def test_from_judgments_and_dismissals() -> None:
    judgment = JudgmentFinding(
        kind="placeholder_as_label",
        quote='textbox "Phone"',
        selectors=["#phone"],
        title="Placeholder as label",
        user_impact="Hint vanishes",
        severity="serious",
    )
    [item] = from_judgments(0, "https://a.gov/", "aria", [judgment])
    assert item.id == "aria:p0:j0" and item.wcag_sc == ["3.3.2"] and item.confidence == "candidate"

    items = [_ev("v"), _ev("c", confidence="candidate")]
    findings = [
        SpecialistFinding(
            evidence_ids=["v", "c"],
            title="t",
            user_impact="u",
            severity="minor",
            false_positive=True,
        )
    ]
    assert dismissed_ids(items, findings) == {"c"}  # violations can't be dismissed


def test_digest() -> None:
    text = digest([_ev("axe:p0:image-alt", instances=3, selectors=["#a", "#b"])])
    assert text.startswith("[axe:p0:image-alt] axe/image-alt | violation | critical | SC 1.1.1")
    assert "(+1 more)" in text
    assert digest([]) == "(no findings)"
    assert "none (best practice)" in digest([_ev("x", wcag_sc=[], confidence="best_practice")])


# ---- clusters --------------------------------------------------------------------------


def test_build_cluster_computes_fields() -> None:
    items = [
        _ev("a", page_index=1, page_url="https://a.gov/b", impact="serious", selectors=["#x"]),
        _ev(
            "b",
            source="vision",
            kind="alt_not_descriptive",
            confidence="candidate",
            selectors=["#x", "#y"],
        ),
        _ev("c", page_index=0, page_url="https://a.gov/", wcag_sc=["1.4.11", "1.1.1"]),
    ]
    c = build_cluster("c1", title="Images", root_cause="CMS", items=items, origin="auditor")
    assert c.pages == ["https://a.gov/", "https://a.gov/b"] and c.page_count == 2
    assert c.wcag_sc == ["1.1.1", "1.4.11"]
    assert c.impact == "critical" and c.confidence == "violation"
    assert c.source_agents == ["axe", "vision"] and c.selectors == ["#x", "#y", "#img"]


def test_finalize_keeps_unclustered_evidence() -> None:
    evidence = [
        _ev("axe:p0:image-alt"),
        _ev("axe:p1:image-alt", page_index=1, page_url="https://a.gov/b"),
        _ev("kb:p0:0", source="keyboard", kind="focus_trap", wcag_sc=["2.1.2"]),
    ]
    drafts = [
        ClusterDraft(
            title="Gallery images",
            root_cause="Template",
            evidence_ids=["axe:p0:image-alt", "axe:p1:image-alt"],
        ),
        ClusterDraft(title="Ghost", root_cause="x", evidence_ids=["gone"]),
    ]
    clusters = finalize_clusters(drafts, evidence)
    assert [(c.id, c.origin) for c in clusters] == [("c1", "auditor"), ("c2", "baseline")]
    assert clusters[0].page_count == 2
    assert clusters[1].title == "Keyboard focus gets trapped"
    assert sorted(e for c in clusters for e in c.evidence_ids) == sorted(e.id for e in evidence)


def test_baseline_groups_by_kind_across_pages() -> None:
    evidence = [
        _ev(
            "axe:p0:region",
            kind="region",
            impact="moderate",
            confidence="best_practice",
            wcag_sc=[],
            detail="All content should be contained by landmarks",
        ),
        _ev("axe:p0:image-alt"),
        _ev("axe:p1:image-alt", page_index=1, page_url="https://a.gov/b"),
        _ev("axe:p0:image-alt:review", confidence="candidate", detail="Needs review: x"),
    ]
    clusters = baseline_clusters(evidence)
    assert [c.evidence_ids for c in clusters] == [
        ["axe:p0:image-alt", "axe:p1:image-alt"],
        ["axe:p0:image-alt:review"],
        ["axe:p0:region"],
    ]
    assert clusters[0].title == "Images must have alternate text"
    assert clusters[2].title == "All content should be contained by landmarks"


# ---- triage ----------------------------------------------------------------------------


def _clusters() -> list[Any]:
    evidence = [
        _ev("a", kind="image-alt"),
        _ev("b", kind="color-contrast", impact="serious", page_index=1, page_url="https://a.gov/b"),
        _ev("b2", kind="color-contrast", impact="serious"),
        _ev(
            "c",
            source="vision",
            kind="alt_not_descriptive",
            confidence="candidate",
            impact="serious",
            page_index=1,
            page_url="https://a.gov/b",
        ),
        _ev("d", kind="region", confidence="best_practice", impact="minor", wcag_sc=[]),
    ]
    return baseline_clusters(evidence)


def test_baseline_triage_is_deterministic_and_selects_top_n() -> None:
    clusters = _clusters()
    issues = finalize_triage(None, clusters, top_n=2)
    assert [i.priority for i in issues] == list(range(1, len(clusters) + 1))
    assert [i.selected for i in issues] == [True, True] + [False] * (len(clusters) - 2)
    assert all(i.origin == "baseline" for i in issues)
    by_id = {i.cluster_id: i for i in issues}
    contrast = next(c for c in clusters if "b" in c.evidence_ids)
    assert by_id[contrast.id].reach == 2
    assert issues == finalize_triage(None, clusters, top_n=2)


def test_triage_draft_ratings_and_merges() -> None:
    clusters = _clusters()
    alt = next(c for c in clusters if c.evidence_ids == ["a"])
    vision = next(c for c in clusters if c.evidence_ids == ["c"])
    region = next(c for c in clusters if c.evidence_ids == ["d"])
    draft = TriageDraft(
        issues=[
            TriageItem(cluster_id=region.id, user_impact=5, fix_effort="low", rationale="r"),
            TriageItem(cluster_id=alt.id, user_impact=5, fix_effort="low", rationale="alt"),
        ],
        merges=[Merge(cluster_id=vision.id, into=alt.id, reason="same images")],
    )
    issues = finalize_triage(draft, clusters, top_n=8)
    ids = [i.cluster_id for i in issues]
    assert vision.id not in ids
    top = issues[0]
    assert top.cluster_id == alt.id and top.merged_cluster_ids == [vision.id]
    assert top.reach == 2 and top.origin == "triage_lead" and top.rationale == "alt"
    # best-practice region rated 5/low still scores below violations (confidence factor 0.4)
    assert {i.cluster_id: i for i in issues}[region.id].score == pytest.approx(5 * 1.0 * 0.4)


# ---- fixtures: every seeded deterministic issue survives to a baseline cluster ---------


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def fixture_evidence(
    browser: Browser, fixture_base_url: str, tool_settings: Settings
) -> dict[str, list[EvidenceItem]]:
    out: dict[str, list[EvidenceItem]] = {}
    for n, page in enumerate(load_expected().pages):
        url = f"{fixture_base_url}/{page}"
        async with open_page(url, browser=browser, settings=tool_settings) as session:
            axe = await run_axe(session.page, settings=tool_settings)
            aria = await aria_snapshot(session.page, settings=tool_settings)
            kb = await keyboard_walk(session.page, settings=tool_settings)
        out[page] = from_axe(n, axe) + from_aria(n, aria) + from_keyboard(n, kb)
    return out


def _seeded() -> list[tuple[str, ExpectedIssue]]:
    return [
        (page, issue)
        for page, spec in load_expected().pages.items()
        for issue in spec.issues
        if issue.detector in DETERMINISTIC
    ]


@pytest.mark.browser
@pytest.mark.parametrize(("page", "issue"), _seeded(), ids=[i.id for _, i in _seeded()])
async def test_seeded_issue_reaches_a_cluster(
    fixture_evidence: dict[str, list[EvidenceItem]], page: str, issue: ExpectedIssue
) -> None:
    evidence = fixture_evidence[page]
    source = {"axe": "axe", "aria": "aria", "keyboard": "keyboard"}[issue.detector]
    hits = [
        e
        for e in evidence
        if e.source == source
        and e.kind == issue.rule
        and (issue.selector is None or any(issue.selector in s for s in e.selectors))
        and (issue.name is None or issue.name in e.detail)
    ]
    assert hits, f"{issue.id}: no evidence; got {[(e.source, e.kind) for e in evidence]}"
    if issue.wcag_sc:
        assert set(issue.wcag_sc) <= set(hits[0].wcag_sc)
    clusters = baseline_clusters(evidence)
    assert any(hits[0].id in c.evidence_ids for c in clusters)
    triaged = finalize_triage(None, clusters, top_n=8)
    assert len(triaged) == len(clusters)
