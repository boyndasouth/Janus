"""Agent output validators: everything an LLM references must exist in the given context."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from curbcut.models.agents import (
    JUDGMENT_SC,
    SCREEN_READER_KINDS,
    AuditorOutput,
    CrawlPlan,
    SpecialistReview,
    TriageDraft,
    VisionReview,
)


def _ok[T: BaseModel](model: type[T], data: dict[str, Any], ctx: dict[str, Any]) -> T:
    return model.model_validate(data, context=ctx)


def _bad(model: type[BaseModel], data: dict[str, Any], ctx: dict[str, Any], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        model.model_validate(data, context=ctx)


def _page(url: str) -> dict[str, str]:
    return {"url": url, "reason": "r", "template_guess": "t"}


# ---- CrawlPlan -------------------------------------------------------------------------

PLAN_CTX: dict[str, Any] = {
    "candidates": {"https://a.gov/", "https://a.gov/about", "https://a.gov/blog/1"},
    "required": ["https://a.gov/"],
    "page_budget": 2,
}


def test_crawl_plan_valid() -> None:
    plan = _ok(
        CrawlPlan, {"pages": [_page("https://a.gov/"), _page("https://a.gov/about")]}, PLAN_CTX
    )
    assert [p.url for p in plan.pages] == ["https://a.gov/", "https://a.gov/about"]


@pytest.mark.parametrize(
    ("pages", "match"),
    [
        (["https://a.gov/", "https://evil.example/"], "candidate list"),
        (["https://a.gov/", "https://a.gov/about", "https://a.gov/blog/1"], "at most 2"),
        (["https://a.gov/about"], "must be included"),
        (["https://a.gov/", "https://a.gov/"], "must not repeat"),
    ],
)
def test_crawl_plan_rejects(pages: list[str], match: str) -> None:
    _bad(CrawlPlan, {"pages": [_page(u) for u in pages]}, PLAN_CTX, match)


# ---- SpecialistReview ------------------------------------------------------------------

SR_CTX: dict[str, Any] = {
    "evidence_ids": {"aria:p0:0", "aria:p0:1"},
    "judgment_kinds": set(SCREEN_READER_KINDS),
    "source_text": '- textbox "Phone" \n- link "click here"',
    "selectors": {"#phone", "#more"},
}


def _judgment(**over: Any) -> dict[str, Any]:
    base = {
        "kind": "placeholder_as_label",
        "quote": 'textbox "Phone"',
        "selectors": ["#phone"],
        "title": "Phone field only has a placeholder",
        "user_impact": "The hint disappears when typing.",
        "severity": "serious",
    }
    return base | over


def test_specialist_review_valid() -> None:
    review = _ok(
        SpecialistReview,
        {
            "findings": [
                {
                    "evidence_ids": ["aria:p0:1"],
                    "title": "Vague link",
                    "user_impact": "x",
                    "severity": "moderate",
                }
            ],
            "judgments": [_judgment(quote='TEXTBOX   "phone"')],  # whitespace/case-insensitive
        },
        SR_CTX,
    )
    assert JUDGMENT_SC[review.judgments[0].kind] == ["3.3.2"]


@pytest.mark.parametrize(
    ("data", "match"),
    [
        (
            {
                "findings": [
                    {
                        "evidence_ids": ["aria:p9:9"],
                        "title": "t",
                        "user_impact": "u",
                        "severity": "minor",
                    }
                ]
            },
            "unknown evidence_ids",
        ),
        ({"judgments": [_judgment(kind="illogical_focus_order")]}, "not allowed for this agent"),
        ({"judgments": [_judgment(quote="button Submit")]}, "copied exactly"),
        ({"judgments": [_judgment(selectors=["#invented"])]}, "selectors must come from"),
        ({"judgments": [_judgment(kind="made_up_kind")]}, "kind"),
    ],
)
def test_specialist_review_rejects(data: dict[str, Any], match: str) -> None:
    _bad(SpecialistReview, data, SR_CTX, match)


def test_llm_supplied_sc_is_ignored() -> None:
    review = _ok(SpecialistReview, {"judgments": [_judgment(wcag_sc=["9.9.9"])]}, SR_CTX)
    assert "wcag_sc" not in review.judgments[0].model_dump()
    assert JUDGMENT_SC[review.judgments[0].kind] == ["3.3.2"]


def test_findings_need_evidence() -> None:
    _bad(
        SpecialistReview,
        {"findings": [{"evidence_ids": [], "title": "t", "user_impact": "u", "severity": "minor"}]},
        SR_CTX,
        "at least 1",
    )


# ---- VisionReview ----------------------------------------------------------------------


def test_vision_review_only_known_images() -> None:
    judgment = {
        "selector": "#lake",
        "verdict": "not_descriptive",
        "description": "A lake",
        "suggested_alt": "Calm lake at dawn",
        "rationale": "Alt is a filename",
    }
    _ok(VisionReview, {"images": [judgment]}, {"selectors": {"#lake"}})
    _bad(VisionReview, {"images": [judgment]}, {"selectors": {"#other"}}, "unknown selectors")
    _bad(VisionReview, {"images": [judgment | {"verdict": "great"}]}, {}, "verdict")


# ---- AuditorOutput ---------------------------------------------------------------------


def _cluster(ids: list[str]) -> dict[str, Any]:
    return {"title": "t", "root_cause": "r", "evidence_ids": ids}


def test_auditor_partition() -> None:
    ctx = {"evidence_ids": {"a", "b", "c"}}
    _ok(AuditorOutput, {"clusters": [_cluster(["a", "b"]), _cluster(["c"])]}, ctx)
    _bad(AuditorOutput, {"clusters": [_cluster(["a"]), _cluster(["a"])]}, ctx, "more than one")
    _bad(AuditorOutput, {"clusters": [_cluster(["zzz"])]}, ctx, "unknown evidence_id")
    _bad(AuditorOutput, {"clusters": [_cluster([])]}, ctx, "at least 1")


# ---- TriageDraft -----------------------------------------------------------------------


def _rating(cid: str, **over: Any) -> dict[str, Any]:
    return {"cluster_id": cid, "user_impact": 4, "fix_effort": "low", "rationale": "r"} | over


def test_triage_draft() -> None:
    ctx = {"cluster_ids": {"c1", "c2", "c3"}}
    merge = {"cluster_id": "c2", "into": "c1", "reason": "same images"}
    _ok(TriageDraft, {"issues": [_rating("c1")], "merges": [merge]}, ctx)
    _bad(TriageDraft, {"issues": [_rating("c9")]}, ctx, "unknown cluster ids")
    _bad(TriageDraft, {"issues": [_rating("c1"), _rating("c1")]}, ctx, "at most once")
    _bad(TriageDraft, {"issues": [_rating("c1", user_impact=7)]}, ctx, "less than or equal")
    _bad(TriageDraft, {"merges": [merge | {"into": "c2"}]}, ctx, "itself")
    _bad(
        TriageDraft,
        {"merges": [merge, {"cluster_id": "c1", "into": "c3", "reason": "x"}]},
        ctx,
        "must not themselves be merged",
    )


def test_bracketed_ids_are_accepted() -> None:
    out = _ok(AuditorOutput, {"clusters": [_cluster(["[a]", " b "])]}, {"evidence_ids": {"a", "b"}})
    assert out.clusters[0].evidence_ids == ["a", "b"]
    draft = _ok(
        TriageDraft,
        {
            "issues": [_rating("[c1]")],
            "merges": [{"cluster_id": "[c2]", "into": "c1", "reason": "x"}],
        },
        {"cluster_ids": {"c1", "c2"}},
    )
    assert draft.issues[0].cluster_id == "c1" and draft.merges[0].cluster_id == "c2"
    _bad(AuditorOutput, {"clusters": [_cluster(["[zzz]"])]}, {"evidence_ids": {"a"}}, "unknown")
