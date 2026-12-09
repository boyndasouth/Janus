"""ScanFlow end-to-end on fixtures (Chromium), with a scripted per-agent router (no network).

The fake router answers by agent (from the request metadata) and builds valid replies from the
prompt itself, so concurrent agents can run in any order.
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Callable
from typing import Any, cast

import httpx
import openai
import pytest
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from janus.cli import main
from janus.core.config import Settings
from janus.core.ssrf import UrlRejectedError
from janus.flows.run import run_scan, scan_status
from janus.flows.scan_flow import revisit_plan
from janus.llm.quota import WATCHER
from janus.llm.router import Family, chains, group_name, provider_of
from janus.models.crawl import CrawlCandidate, CrawlResult, RobotsRules
from janus.models.scan import ScanState
from janus.render import render_scan
from tests.llm_fakes import Events, model_response

_EVIDENCE = re.compile(r"^\[([^\]]+)\] (\w+)/(\S+) \|", re.M)
_CLUSTER = re.compile(r"^\[(c\d+)\] ", re.M)
_IMAGE = re.compile(r"^Image \d+: (\S+) \| src: [^|]* \| alt: ([^|]*) \|", re.M)


def _user_text(messages: list[dict[str, Any]]) -> str:
    content: object = messages[-1]["content"]
    if isinstance(content, list):
        parts = cast(list[dict[str, str]], content)
        return " ".join(p.get("text", "") for p in parts if p.get("type") == "text")
    return str(content)


_ISSUE_LINE = re.compile(r"^\[(c\d+)\] .* \| status (\w+)", re.M)
_CLAIM_ID = re.compile(r"^(summary\[\d+\]|issue:c\d+|next\[\d+\]): ", re.M)


def _reply_for(agent: str, prompt: str) -> dict[str, Any]:
    if agent == "fix_author":
        return _fix_reply(prompt, smart_fix, {})
    if agent == "compliance_reporter":
        issues = _ISSUE_LINE.findall(prompt)
        revised = "(fix every one):\n-" in prompt
        lead = "Some" if revised else "Automated checks found"
        return {
            "executive_summary": [
                {"text": f"{lead} problems on the audited pages need attention.", "refs": ["scan"]},
                {"text": "Fixes marked as verified passed re-testing in a browser.",
                 "refs": [c for c, s in issues if s == "fixed_verified"] or ["scan"]},
            ],
            "issue_explanations": [
                {"cluster_id": c, "plain_language": "People using assistive technology are "
                 "affected by this problem.", "refs": [c]}
                for c, _ in issues[:3]
            ],
            "next_steps": [{"text": "Review the issues that need a person.", "refs": ["scan"]}],
        }  # fmt: skip
    if agent == "honesty_critic":
        return {"violations": []}
    if agent == "crawl_planner":
        budget = int(re.search(r"Page budget: (\d+)", prompt).group(1))  # type: ignore[union-attr]
        required = re.search(r"must be included: (.*)", prompt).group(1).split(", ")  # type: ignore[union-attr]
        block = prompt.split("<page_data>")[1].split("</page_data>")[0]
        urls = [line.split(" | ")[0].strip() for line in block.strip().splitlines()]
        chosen = list(dict.fromkeys([u for u in required if u != "(none)"] + urls))[:budget]
        return {
            "pages": [{"url": u, "reason": "template", "template_guess": "page"} for u in chosen]
        }
    if agent in ("keyboard_navigator", "screen_reader_simulator"):
        ids = [m.group(1) for m in _EVIDENCE.finditer(prompt)]
        return {
            "findings": [
                {
                    "evidence_ids": [i],
                    "title": f"Finding {i}",
                    "user_impact": "Hard to use",
                    "severity": "serious",
                }
                for i in ids
            ]
        }
    if agent == "vision_inspector":
        images: list[dict[str, Any]] = []
        for sel, alt in _IMAGE.findall(prompt):
            alt = alt.strip()
            if alt == "(absent)":
                verdict = "missing"
            elif re.search(r"\.(jpe?g|png|svg)'?$|^'image'$", alt, re.I):
                verdict = "not_descriptive"
            elif alt == "''":
                verdict = "decorative_ok"
            else:
                verdict = "ok"
            images.append(
                {
                    "selector": sel,
                    "verdict": verdict,
                    "description": "A picture.",
                    "suggested_alt": "A kayak" if verdict != "ok" else None,
                    "rationale": "Scripted.",
                }
            )
        return {"images": images}
    if agent == "auditor":
        groups: dict[str, list[str]] = {}
        for eid, _source, kind in _EVIDENCE.findall(prompt):
            groups.setdefault(kind, []).append(eid)
        return {
            "clusters": [
                {"title": f"Cluster {k}", "root_cause": f"Cause {k}", "evidence_ids": ids}
                for k, ids in groups.items()
            ]
        }
    if agent == "triage_lead":
        return {
            "issues": [
                {
                    "cluster_id": c,
                    "user_impact": 4,
                    "fix_effort": "low",
                    "rationale": "Scripted rating",
                }
                for c in _CLUSTER.findall(prompt)
            ]
        }
    raise AssertionError(f"unexpected agent {agent}")


_ISSUE = re.compile(r"^### Issue \[(c\d+)\]", re.M)
_SNAP = re.compile(r"^page (\d+) \| (\S+) \| full element\n  html: (.*)$", re.M)
_VISION = re.compile(r"^vision \| page (\d+) \| (\S+) \| .* \| alt to use: (.*)$", re.M)

FixScript = Callable[[str, str, int], dict[str, Any] | None]
"""(cluster id, the issue's prompt section, attempt) -> a fix draft, or None for cannot_fix."""


def smart_fix(cid: str, section: str, attempt: int) -> dict[str, Any] | None:
    """A plausible Fix Author: vision alt text, native buttons, wrapping labels."""
    allowed = re.search(r"Allowed patch_type: (.*)", section).group(1)  # type: ignore[union-attr]
    alts = _VISION.findall(section)
    if alts and "attr" in allowed:
        edits = [
            {"page_index": int(n), "selector": sel,
             "set": {"alt": "" if alt.startswith("(empty") else ast.literal_eval(alt)}}
            for n, sel, alt in alts
        ]  # fmt: skip
        return {"cluster_id": cid, "patch_type": "attr", "rationale": "vision", "attr_edits": edits}
    edits: list[dict[str, Any]] = []
    for n, sel, html in _SNAP.findall(section):
        if "html" not in allowed:
            break
        if html.startswith("<div") and "onclick" in html:
            after = '<button type="button"' + html[4:].rsplit("</div>", 1)[0] + "</button>"
        elif html.startswith("<input") and "label" in section:
            after = f"<label>Field {html}</label>"
        else:
            continue
        edits.append({"page_index": int(n), "selector": sel, "after_html": after})
    if edits:
        return {"cluster_id": cid, "patch_type": "html", "rationale": "native", "html_edits": edits}
    return None


def _fix_reply(prompt: str, script: FixScript, attempts: dict[str, int]) -> dict[str, Any]:
    sections = re.split(r"(?=^### Issue \[)", prompt, flags=re.M)
    fixes: list[dict[str, Any]] = []
    cannot: list[dict[str, str]] = []
    for section in sections:
        match = _ISSUE.match(section)
        if not match:
            continue
        cid = match.group(1)
        attempts[cid] = attempts.get(cid, 0) + 1
        draft = script(cid, section, attempts[cid])
        if draft is None:
            cannot.append({"cluster_id": cid, "reason": "Scripted: needs a script change."})
        else:
            fixes.append(draft)
    return {"fixes": fixes, "cannot_fix": cannot}


class AgentScriptRouter:
    def __init__(
        self,
        fail_with: Exception | None = None,
        fix_script: FixScript = smart_fix,
        critic_flags: list[str] | None = None,
        fix_tail: str = "",
    ) -> None:
        self.fail_with = fail_with
        self.fix_script = fix_script
        self.critic_flags = critic_flags or []
        self.fix_tail = fix_tail
        """Appended to every Fix Author reply (stray characters after the JSON object)."""
        self.fix_models: list[str] = []
        self.prompts: dict[str, list[str]] = {}
        self.fix_attempts: dict[str, int] = {}
        self.fix_prompts: list[str] = []
        self.agents: list[str] = []

    async def acompletion(self, *, model: str, messages: list[dict[str, Any]], **kw: Any) -> Any:
        agent = kw["metadata"]["agent"]
        self.agents.append(agent)
        if self.fail_with is not None:
            raise self.fail_with
        vision = isinstance(messages[-1]["content"], list)
        assert vision == (agent == "vision_inspector"), agent
        assert model.startswith("vision|" if vision else "text|")
        prompt = _user_text(messages)
        self.prompts.setdefault(agent, []).append(prompt)
        if agent == "honesty_critic" and self.critic_flags:
            ids = set(_CLAIM_ID.findall(prompt))
            reply: dict[str, Any] = {
                "violations": [
                    {"claim": c, "rule": "overclaim", "explanation": "Claims too much."}
                    for c in self.critic_flags
                    if c in ids
                ]
            }
            return model_response(json.dumps(reply))
        if agent == "fix_author":
            if messages[-1]["role"] == "user" and "### Issue" not in prompt:
                prompt = _user_text(messages[:2])  # a validation retry: answer the same issues
            self.fix_prompts.append(prompt)
            self.fix_models.append(model)
            reply = _fix_reply(prompt, self.fix_script, self.fix_attempts)
            return model_response(json.dumps(reply) + self.fix_tail)
        else:
            reply = _reply_for(agent, prompt)
        return model_response(json.dumps(reply))


def flow_settings(tool_settings: Settings, **over: Any) -> Settings:
    return tool_settings.model_copy(
        update={
            "llm_primary_model": "gemini/primary",
            "llm_fallback_models": ["groq/fallback"],
            "max_concurrent_pages": 2,
            "page_collection_parallelism": 3,
            "max_vision_images_per_page": 3,
        }
        | over
    )


# ---- full pipeline with scripted agents ------------------------------------------------


@pytest.mark.browser
async def test_fixture04_through_triage(
    fixture_base_url: str, tool_settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    router = AgentScriptRouter()
    events = Events()
    state = await run_scan(
        f"{fixture_base_url}/04-div-button-images.html",
        settings=flow_settings(tool_settings),
        page_budget=1,
        scan_id="scan-04",
        emit=events,
        router=router,
    )
    assert not state.ai_unavailable and state.partial_reason is None
    [page] = state.pages
    assert sorted(page.agents_run) == [
        "keyboard_navigator",
        "screen_reader_simulator",
        "vision_inspector",
    ]
    vision = {e.selectors[0]: e.kind for e in page.evidence if e.source == "vision"}
    assert vision == {
        "#no-alt": "alt_missing",
        "#filename-alt": "alt_not_descriptive",  # seeded f04-img-filename-alt
        "#generic-alt": "alt_not_descriptive",  # seeded f04-img-generic-alt
    }
    kinds = {e.kind for e in page.evidence}
    assert {"image-alt", "unreachable_interactive"} <= kinds  # deterministic seeds
    assert state.clusters and all(c.origin == "auditor" for c in state.clusters)
    assert state.triaged and all(t.origin == "triage_lead" for t in state.triaged)
    assert sum(t.selected for t in state.triaged) == min(8, len(state.triaged))

    assert state.usage is not None and state.tokens_used == state.usage.total.total_tokens > 0
    assert set(state.usage.by_agent) == {
        "keyboard_navigator",
        "screen_reader_simulator",
        "vision_inspector",
        "auditor",
        "triage_lead",
        "fix_author",
        "compliance_reporter",
        "honesty_critic",
    }
    assert set(state.usage.by_provider) == {"gemini"}

    types = events.types()
    assert types[0] == "scan.started" and types[-1] == "scan.finished"
    steps = [p["step"] for t, _, p in events.items if t == "step.started"]
    assert steps[:6] == ["plan", "detect", "cluster", "triage", "prepare_fixes", "author_fixes"]
    assert steps[6] == "verify_fixes"
    assert steps[-3:] == ["final_audit", "write_report", "honesty_check"]

    # remediation: the clickable div becomes a native button and verifies; alt text from the
    # Vision Inspector is applied but needs a human to confirm accuracy
    by_kind = {k: item for item in state.remediation.values() for k in item.kinds}
    button = by_kind["unreachable_interactive"]
    assert button.status == "verified", button.reason
    assert button.combined_ok is True
    [attempt] = button.attempts
    assert attempt.verification is not None
    assert attempt.verification.applied[0].after_html.startswith('<button type="button"')
    for kind in ("image-alt", "alt_not_descriptive"):
        assert by_kind[kind].status == "needs_human", by_kind[kind].reason
        assert "accurately" in (by_kind[kind].reason or "")
    assert state.final_audit is not None and state.final_audit.ran
    assert state.score_before is not None and state.score_after is not None
    assert state.score_after > state.score_before
    assert "verify.finished" in types and "audit.final" in types

    report = state.report
    assert report is not None and report.origin == "ai"
    assert report.critic.ran and report.critic.passes == 1 and not report.critic.violations
    assert report.summary[0].text.startswith("Automated checks found")
    assert report.score_before == state.score_before and report.score_after == state.score_after
    assert [f.cluster_id for f in report.verified_fixes] == [button.cluster_id]
    assert {"captions", "alt_accuracy"} <= {i.id for i in report.manual_checklist}
    assert "report.final" in types and types.index("report.final") < types.index("scan.finished")
    assert "page.detected" in types and "triage.selected" in types
    assert "Flow Started" not in capsys.readouterr().out  # CrewAI console panels suppressed

    text = render_scan(state)
    assert "Issue clusters" in text and "by agent:" in text and "vision_inspector" in text
    for banned in ("compliant", "fully accessible", "ada certified"):
        assert banned not in text.lower()
    assert "Remediation (" in text and f"VERIFIED [{button.cluster_id}]" in text
    assert "      --- before (page 0, #fake-button)" in text
    assert '      -<div id="fake-button"' in text and '      +<button type="button"' in text
    assert "keyboard:unreachable_interactive 1 → 0" in text
    assert "NEEDS HUMAN" in text and "accurately" in text
    assert f"Score (automated checks only): {state.score_before} → {state.score_after}" in text
    assert "Report (AI-written; Honesty Critic: passed):" in text
    assert "What automated testing can't tell you:" in text
    assert "Whether alt text describes each image accurately (because: images found)" in text


@pytest.mark.browser
async def test_site_uses_crawl_planner(site_base_url: str, tool_settings: Settings) -> None:
    router = AgentScriptRouter()
    state = await run_scan(
        f"{site_base_url}/index.html",
        settings=flow_settings(tool_settings),
        page_budget=2,
        emit=Events(),
        router=router,
    )
    assert state.plan_origin == "crawl_planner"
    assert len(state.pages) == 2
    assert state.pages[0].url == f"{site_base_url}/"  # /index.html folded into /
    assert len({p.url for p in state.pages}) == 2
    assert state.crawl is not None and state.crawl.robots.status == "ok"
    assert router.agents.count("crawl_planner") == 1
    assert all("private" not in p.url for p in state.pages)  # robots.txt Disallow respected


@pytest.mark.browser
async def test_rescan_audits_the_earlier_pages_again(
    site_base_url: str, tool_settings: Settings
) -> None:
    first = await run_scan(
        f"{site_base_url}/index.html",
        settings=flow_settings(tool_settings),
        page_budget=2,
        emit=Events(),
        router=AgentScriptRouter(),
    )
    earlier = [p.url for p in first.pages]
    router = AgentScriptRouter()
    again = await run_scan(
        f"{site_base_url}/index.html",
        settings=flow_settings(tool_settings),
        page_budget=2,
        emit=Events(),
        router=router,
        # in reverse order, plus a page robots.txt disallows: it is dropped, not audited
        revisit=[*reversed(earlier), f"{site_base_url}/private/"],
    )
    assert again.plan_origin == "previous_scan"
    assert [p.url for p in again.pages] == list(reversed(earlier))
    assert "crawl_planner" not in router.agents  # no request spent on the plan
    assert "the scan this one repeats" in render_scan(again)


def _crawl_result(urls: list[str], budget: int = 2) -> CrawlResult:
    candidates = [
        CrawlCandidate(url=u, source="start" if n == 0 else "link", pattern=f"/p{n}")
        for n, u in enumerate(urls)
    ]
    return CrawlResult(
        start_url=urls[0], final_url=urls[0], registrable_domain="a.gov",
        robots=RobotsRules(robots_url="https://a.gov/robots.txt", status="missing", rules=[],
                           sitemaps=[]),
        page_budget=budget, selected=candidates[:budget], candidates=candidates, skipped=[],
    )  # fmt: skip


def test_revisit_plan_keeps_found_pages_in_order_up_to_the_budget() -> None:
    result = _crawl_result(["https://a.gov/", "https://a.gov/b", "https://a.gov/c"])
    plan = revisit_plan(
        result, ["https://A.gov/c#x", "https://a.gov/gone", "https://a.gov/c", "https://a.gov/"]
    )
    assert plan is not None
    assert [p.url for p in plan.pages] == ["https://a.gov/c", "https://a.gov/"]
    assert plan.pages[0].template_guess == "/p2"
    assert revisit_plan(result, ["https://a.gov/gone"]) is None
    assert revisit_plan(result, []) is None
    one = revisit_plan(_crawl_result(["https://a.gov/", "https://a.gov/b"], budget=1),
                       ["https://a.gov/b", "https://a.gov/"])  # fmt: skip
    assert one is not None and [p.url for p in one.pages] == ["https://a.gov/b"]


# ---- degradation -----------------------------------------------------------------------


@pytest.mark.browser
async def test_no_llm_gives_deterministic_results(
    fixture_base_url: str, tool_settings: Settings
) -> None:
    events = Events()
    state = await run_scan(
        f"{fixture_base_url}/04-div-button-images.html",
        settings=flow_settings(tool_settings),
        page_budget=1,
        emit=events,
        use_llm=False,
    )
    assert state.ai_unavailable and "turned off" in (state.ai_unavailable_reason or "")
    assert state.clusters and all(c.origin == "baseline" for c in state.clusters)
    assert all(t.origin == "baseline" for t in state.triaged)
    assert state.usage is not None and state.usage.total.requests == 0
    assert "ai.unavailable" in events.types()
    assert "AI analysis unavailable - showing automated checks." in render_scan(state)
    # fixes are written by AI: nothing attempted, and the scan is not "partial" because of it
    assert state.remediation
    assert all(i.status in ("not_attempted", "needs_human") for i in state.remediation.values())
    assert any("AI unavailable" in (i.reason or "") for i in state.remediation.values())
    assert state.remediation_stopped is None and scan_status(state) == "completed"
    assert state.final_audit is not None and not state.final_audit.ran
    assert state.score_before is not None and state.score_after is None
    report = state.report
    assert report is not None and report.origin == "deterministic"
    assert report.ai_banner == "AI analysis unavailable - showing automated checks."
    assert report.verified_fixes == [] and report.manual_checklist


@pytest.mark.browser
async def test_all_providers_down_degrades(fixture_base_url: str, tool_settings: Settings) -> None:
    err = openai.APIConnectionError(request=httpx.Request("POST", "https://llm.invalid/"))
    events = Events()
    state = await run_scan(
        f"{fixture_base_url}/04-div-button-images.html",
        settings=flow_settings(tool_settings),
        page_budget=1,
        emit=events,
        router=AgentScriptRouter(fail_with=err),
    )
    assert state.ai_unavailable_reason == "The AI providers could not be reached."
    [unavailable] = [p for t, _, p in events.items if t == "ai.unavailable"]
    assert unavailable == {"code": "llm_unavailable", "message": state.ai_unavailable_reason}
    assert state.pages[0].agents_failed  # specialists tried and failed
    assert state.clusters and all(c.origin == "baseline" for c in state.clusters)
    assert events.types().count("ai.unavailable") == 1
    assert state.usage is not None and state.usage.total.failures >= 1


@pytest.mark.browser
async def test_token_budget_gives_partial_results(
    fixture_base_url: str, tool_settings: Settings
) -> None:
    state = await run_scan(
        f"{fixture_base_url}/04-div-button-images.html",
        settings=flow_settings(tool_settings, max_tokens_per_scan=1, page_collection_parallelism=1),
        page_budget=1,
        emit=Events(),
        router=AgentScriptRouter(),
    )
    assert state.partial_reason and "tokens budget exceeded" in state.partial_reason
    assert state.clusters  # deterministic clusters still reported
    assert "Partial results" in render_scan(state)


async def test_unsafe_url_rejected(tool_settings: Settings) -> None:
    with pytest.raises(UrlRejectedError):
        await run_scan(
            "http://169.254.169.254/latest/meta-data/",
            settings=flow_settings(tool_settings),
            page_budget=1,
            emit=Events(),
        )


# ---- CLI -------------------------------------------------------------------------------


@pytest.mark.browser
def test_cli_scan_no_llm(
    fixture_base_url: str,
    tool_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("janus.cli.get_settings", lambda: tool_settings)
    code = main(
        ["scan", f"{fixture_base_url}/03-focus-trap-modal.html", "--pages", "1", "--no-llm"]
    )
    out, err = capsys.readouterr()
    assert code == 0
    assert "Issue clusters" in out and "Keyboard focus gets trapped" in out
    assert "not a conformance claim" in out
    assert "[flow] scan.finished" in err  # progress events on stderr
    assert "Report (from templates: AI unavailable: AI analysis was turned off" in out
    assert "! AI analysis unavailable - showing automated checks." in out
    assert "NEEDS HUMAN" in out and "decided without an AI call" in out  # the focus trap
    assert "Score (automated checks only):" in out


def test_cli_scan_no_fix(
    fixture_base_url: str,
    tool_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("janus.cli.get_settings", lambda: tool_settings)
    code = main(
        ["scan", f"{fixture_base_url}/01-form-labels.html", "--pages", "1", "--no-llm",
         "--no-fix", "--quiet"]
    )  # fmt: skip
    out, _ = capsys.readouterr()
    assert code == 0
    assert "Remediation: turned off for this scan (--no-fix)." in out
    assert "Report (from templates" in out and "VERIFIED" not in out


def test_cli_scan_rejects_bad_page_count(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["scan", "https://example.org/", "--pages", "0"])
    assert "--pages must be between 1 and" in capsys.readouterr().err


def test_cli_example_needs_a_database(
    tool_settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = tool_settings.model_copy(update={"database_url": ""})
    monkeypatch.setattr("janus.cli.get_settings", lambda: settings)
    with pytest.raises(SystemExit):
        main(["scan", "https://example.org/", "--example"])
    assert "--example needs DATABASE_URL" in capsys.readouterr().err


def test_state_defaults() -> None:
    assert ScanState().page_budget == 2 and ScanState().pages == []


# ---- pages that could not be audited ---------------------------------------------------


@pytest.mark.browser
async def test_page_that_never_loads_is_not_audited(
    fixture_base_url: str, tool_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def timed_out(*_: Any, **__: Any) -> Any:
        raise PlaywrightTimeoutError('Timeout 20000ms exceeded.\nnavigating to "..."')

    monkeypatch.setattr("janus.flows.scan_flow.open_page", timed_out)
    events = Events()
    state = await run_scan(
        f"{fixture_base_url}/04-div-button-images.html",
        settings=flow_settings(tool_settings),
        page_budget=1,
        emit=events,
        use_llm=False,
    )
    [page] = state.pages
    assert page.status == "not_audited"
    assert page.not_audited_reason == (
        "The page could not be loaded. The page took too long to respond."
    )
    [failed] = [p for t, _, p in events.items if t == "page.not_audited"]
    assert failed["code"] == "page_load_failed"
    assert page.evidence == [] and not state.clusters
    assert scan_status(state) == "partial"
    assert "page.not_audited" in events.types()
    text = render_scan(state)
    assert "Pages audited (0" in text and "NOT audited (1)" in text
    assert "The page could not be loaded. The page took too long" in text
    assert "no issues found" not in text  # never claim a clean result for an unchecked page


@pytest.mark.browser
async def test_time_budget_skip_is_not_audited(
    fixture_base_url: str, tool_settings: Settings
) -> None:
    state = await run_scan(
        f"{fixture_base_url}/04-div-button-images.html",
        settings=flow_settings(tool_settings, max_scan_seconds=0),
        page_budget=1,
        emit=Events(),
        use_llm=False,
    )
    [page] = state.pages
    assert page.status == "not_audited"
    assert page.not_audited_reason == "The scan time budget ran out before this page."
    assert state.skipped_pages == [page.url]
    assert "The scan time budget ran out before this page." in render_scan(state)


# ---- daily quotas: continue on the remaining providers, stop only when a chain is empty --


class QuotaRouter:
    """Emulates LiteLLM's Router: walks [model, *fallbacks]; a provider in `out_of_quota`
    fails with a daily quota the first time (seen by the process-wide watcher, as LiteLLM's
    failure callback would), and is refused before sending once the watcher has it (the
    pre-call check)."""

    def __init__(self, settings: Settings, out_of_quota: set[str]) -> None:
        self.chains = chains(settings)
        self.out_of_quota = out_of_quota
        self.sent: list[str] = []
        """Requests that reached a provider (group names)."""

    async def acompletion(self, *, model: str, messages: list[dict[str, Any]], **kw: Any) -> Any:
        family = cast(Family, model.partition("|")[0])
        groups: list[str]
        if "fallbacks" in kw:
            fallbacks = cast(list[dict[str, list[str]]], kw["fallbacks"])
            groups = [model, *(fallbacks[0][model] if fallbacks else [])]
        else:
            groups = [group_name(family, m) for m in self.chains[family]]
        for group in groups:
            name = group.partition("|")[2]
            if WATCHER.is_exhausted(name):
                continue
            self.sent.append(group)
            if provider_of(name) in self.out_of_quota:
                WATCHER.record(name, "Quota exceeded: GenerateRequestsPerDayPerProjectPerModel")
                continue
            reply = _reply_for(kw["metadata"]["agent"], _user_text(messages))
            return model_response(json.dumps(reply), model=name)
        raise openai.RateLimitError(
            "requests per day (RPD) exceeded",
            response=httpx.Response(429, request=httpx.Request("POST", "https://llm.invalid/")),
            body=None,
        )


def quota_settings(tool_settings: Settings) -> Settings:
    return flow_settings(
        tool_settings,
        llm_vision_fallback_models=["openrouter/v/vision:free"],
        llm_max_concurrency=1,
    )


@pytest.mark.browser
async def test_every_quota_exhausted_still_gives_a_scan_with_a_report(
    fixture_base_url: str, tool_settings: Settings
) -> None:
    """The demo must keep working when every provider is out of daily quota: deterministic
    findings, a code-built report and a plain note that AI steps were skipped."""
    settings = quota_settings(tool_settings)
    state = await run_scan(
        f"{fixture_base_url}/04-div-button-images.html",
        settings=settings,
        page_budget=1,
        emit=Events(),
        router=QuotaRouter(settings, {"gemini", "groq", "openrouter"}),
    )
    assert state.quota_exhausted
    # AI was never available: a finished deterministic scan, not a budget stop
    assert scan_status(state) == "completed" and state.ai_unavailable
    assert state.clusters and all(c.origin == "baseline" for c in state.clusters)
    assert state.report is not None and state.report.origin == "deterministic"
    assert "AI analysis unavailable" in render_scan(state)


@pytest.mark.browser
async def test_exhausted_primary_continues_on_fallbacks(
    fixture_base_url: str, tool_settings: Settings
) -> None:
    settings = quota_settings(tool_settings)
    router = QuotaRouter(settings, {"gemini"})
    events = Events()
    state = await run_scan(
        f"{fixture_base_url}/04-div-button-images.html",
        settings=settings,
        page_budget=1,
        emit=events,
        router=router,
    )
    assert not state.ai_unavailable and not state.quota_exhausted
    assert set(state.providers_exhausted) == {"gemini"}
    assert "GenerateRequestsPerDay" in state.providers_exhausted["gemini"]
    assert state.clusters and all(c.origin == "auditor" for c in state.clusters)
    assert sorted(state.pages[0].agents_run) == [
        "keyboard_navigator",
        "screen_reader_simulator",
        "vision_inspector",
    ]
    # one request reached Gemini; every later call skipped it
    assert sum(g.endswith("gemini/primary") for g in router.sent) == 1
    assert events.types().count("provider.exhausted") == 1
    assert state.usage is not None and {"groq", "openrouter"} <= set(state.usage.by_provider)
    assert scan_status(state) == "completed"
    text = render_scan(state)
    assert "Daily quota exhausted: gemini until" in text
    assert "Continued on the remaining models" in text


@pytest.mark.browser
def test_every_provider_exhausted_stops_with_exit_3(
    fixture_base_url: str,
    tool_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    settings = quota_settings(tool_settings)
    router = QuotaRouter(settings, {"gemini", "groq", "openrouter"})
    monkeypatch.setattr("janus.cli.get_settings", lambda: settings)

    def build(_: Settings) -> QuotaRouter:
        return router

    monkeypatch.setattr("janus.flows.run.build_router", build)
    code = main(["scan", f"{fixture_base_url}/04-div-button-images.html", "--pages", "1"])
    out, err = capsys.readouterr()
    assert code == 3
    assert "STOPPED: every model in an LLM chain is out of daily quota" in err
    assert "LLM use stopped" in out and "AI analysis unavailable" in out
    assert "Issue clusters" in out  # deterministic results are still reported
    # no provider got a second request after reporting its daily quota
    sent = [provider_of(g.partition("|")[2]) for g in router.sent]
    assert sorted(set(sent)) == sorted(sent)


# ---- remediation loop ------------------------------------------------------------------


def ineffective(cid: str, section: str, attempt: int) -> dict[str, Any] | None:
    match = _SNAP.search(section)
    if match is None:
        return None
    n, sel, _ = match.groups()
    return {
        "cluster_id": cid,
        "patch_type": "attr",
        "rationale": "does not help",
        "attr_edits": [{"page_index": int(n), "selector": sel, "set": {"class": "x"}}],
    }


def _label_cluster(state: ScanState) -> Any:
    return next(i for i in state.remediation.values() if i.kinds == ["label"])


@pytest.mark.browser
async def test_rejected_fix_is_retried_with_the_reason(
    fixture_base_url: str, tool_settings: Settings
) -> None:
    def script(cid: str, section: str, attempt: int) -> dict[str, Any] | None:
        return (
            ineffective(cid, section, attempt) if attempt == 1 else smart_fix(cid, section, attempt)
        )

    router = AgentScriptRouter(fix_script=script)
    events = Events()
    state = await run_scan(
        f"{fixture_base_url}/01-form-labels.html",
        settings=flow_settings(tool_settings),
        page_budget=1,
        emit=events,
        router=router,
    )
    label = _label_cluster(state)
    assert label.status == "verified", label.reason
    first, second = label.attempts
    assert first.verification is not None and first.verification.status == "rejected"
    assert "axe:label still fails" in first.verification.reason
    assert second.proposal.attempt == 2 and second.proposal.patch_type == "html"
    retry_prompt = next(p for p in router.fix_prompts if "Previous attempt" in p)
    assert "Previous attempt 1 (attr) was rejected" in retry_prompt
    assert "axe:label still fails" in retry_prompt
    assert "fix.retry" in events.types()
    assert state.fix_rounds == 2
    assert state.score_after is not None and state.score_before is not None
    assert state.score_after > state.score_before


def hiding_label_fix(fixed_on_retry: bool) -> FixScript:
    """An invalid draft (aria-hidden) for the label issue; plausible fixes for the rest."""

    def script(cid: str, section: str, attempt: int) -> dict[str, Any] | None:
        exact = re.search(r"kinds: label$", section, re.M)
        if not exact or (fixed_on_retry and "broke the rules" in section):
            return smart_fix(cid, section, attempt)
        n, sel, _ = _SNAP.search(section).groups()  # type: ignore[union-attr]
        return {"cluster_id": cid, "patch_type": "attr", "rationale": "hide it",
                "attr_edits": [{"page_index": int(n), "selector": sel,
                                "set": {"aria-hidden": "true"}}]}  # fmt: skip

    return script


@pytest.mark.browser
@pytest.mark.parametrize("fixed_on_retry", [False, True])
async def test_one_invalid_fix_does_not_sink_the_batch(
    fixture_base_url: str, tool_settings: Settings, fixed_on_retry: bool
) -> None:
    router = AgentScriptRouter(fix_script=hiding_label_fix(fixed_on_retry))
    events = Events()
    state = await run_scan(
        f"{fixture_base_url}/01-form-labels.html",
        settings=flow_settings(tool_settings),
        page_budget=1,
        emit=events,
        router=router,
    )
    placeholder = next(i for i in state.remediation.values() if i.kinds == ["placeholder_as_label"])
    assert placeholder.status == "verified", placeholder.reason  # kept from the first reply
    first, retry = router.fix_prompts[:2]
    assert first.count("### Issue [") > 1
    assert retry.count("### Issue [") == 1 and "broke the rules" in retry
    assert "must not hide content" in retry
    label = _label_cluster(state)
    if fixed_on_retry:
        assert label.status == "verified", label.reason
    else:
        assert label.status == "needs_human" and not label.attempts
        assert "failed validation twice" in (label.reason or "")
    assert "llm.invalid_output" in events.types()


@pytest.mark.browser
async def test_three_rejections_need_a_human(
    fixture_base_url: str, tool_settings: Settings
) -> None:
    router = AgentScriptRouter(fix_script=ineffective)
    state = await run_scan(
        f"{fixture_base_url}/01-form-labels.html",
        settings=flow_settings(tool_settings),
        page_budget=1,
        emit=Events(),
        router=router,
    )
    label = _label_cluster(state)
    assert label.status == "needs_human"
    assert len(label.attempts) == 3  # first attempt + FIX_MAX_RETRIES (2)
    assert (label.reason or "").startswith("fix rejected 3 times; last: axe:label still fails")
    assert state.fix_rounds == 3
    assert state.score_after is None  # nothing verified, nothing re-audited


@pytest.mark.browser
async def test_request_budget_stops_remediation(
    fixture_base_url: str, tool_settings: Settings
) -> None:
    url = f"{fixture_base_url}/01-form-labels.html"
    probe = await run_scan(
        url, settings=flow_settings(tool_settings), page_budget=1, emit=Events(),
        router=AgentScriptRouter(), fix=False,
    )  # fmt: skip
    assert probe.usage is not None and not probe.remediation
    reporting = {"compliance_reporter", "honesty_critic"}
    detection = sum(u.requests for a, u in probe.usage.by_agent.items() if a not in reporting)
    events = Events()
    state = await run_scan(
        url,
        settings=flow_settings(tool_settings, max_llm_requests_per_scan=detection),
        page_budget=1,
        emit=events,
        router=AgentScriptRouter(),
    )
    assert state.usage is not None and state.usage.total.requests == detection
    assert state.remediation_stopped == "the LLM request budget for this scan is used up"
    pending = [i for i in state.remediation.values() if not i.routed_without_ai]
    assert pending and all(i.status == "not_attempted" for i in pending)
    assert scan_status(state) == "partial"
    assert "remediation.stopped" in events.types()
    report = state.report  # no request left for the Reporter: written from templates
    assert report is not None and report.origin == "deterministic"
    assert "request budget" in (report.origin_note or "")
    assert report.partial_reason == state.remediation_stopped


@pytest.mark.browser
async def test_critic_flag_triggers_one_revision(
    fixture_base_url: str, tool_settings: Settings
) -> None:
    router = AgentScriptRouter(critic_flags=["summary[0]"])
    events = Events()
    state = await run_scan(
        f"{fixture_base_url}/04-div-button-images.html",
        settings=flow_settings(tool_settings),
        page_budget=1,
        emit=events,
        router=router,
    )
    report = state.report
    assert report is not None and report.origin == "ai"
    assert report.critic.passes == 1 and report.critic.revised
    assert [v.claim for v in report.critic.violations] == ["summary[0]"]
    assert report.critic.dropped == []  # the revision rewrote the flagged claim
    assert report.summary[0].text.startswith("Some problems")
    assert len(router.prompts["compliance_reporter"]) == 2
    assert len(router.prompts["honesty_critic"]) == 1  # max one critic loop
    assert "summary[0] (overclaim): Claims too much." in router.prompts["compliance_reporter"][1]
    assert "report.revised" in events.types()


@pytest.mark.browser
async def test_report_failing_the_gate_is_withheld(
    fixture_base_url: str, tool_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import janus.flows.scan_flow as scan_flow

    real = scan_flow.assemble

    def leaky(*args: Any, **kw: Any) -> Any:  # simulate a bug that lets wording through
        return real(*args, **kw).model_copy(update={"origin_note": "now fully accessible"})

    monkeypatch.setattr(scan_flow, "assemble", leaky)
    events = Events()
    state = await run_scan(
        f"{fixture_base_url}/04-div-button-images.html",
        settings=flow_settings(tool_settings),
        page_budget=1,
        emit=events,
        router=AgentScriptRouter(),
    )
    report = state.report
    assert report is not None and report.origin == "deterministic"
    assert "withheld" in (report.origin_note or "")
    assert "report.withheld" in events.types() and "report.final" in events.types()


@pytest.mark.browser
async def test_flagged_claim_is_dropped_without_a_revision(
    fixture_base_url: str, tool_settings: Settings
) -> None:
    url = f"{fixture_base_url}/04-div-button-images.html"
    probe = await run_scan(
        url, settings=flow_settings(tool_settings), page_budget=1, emit=Events(),
        router=AgentScriptRouter(),
    )  # fmt: skip
    assert probe.usage is not None
    # budget: everything up to and including the critic, so no revision can be sent
    used = probe.usage.total.requests
    state = await run_scan(
        url,
        settings=flow_settings(tool_settings, max_llm_requests_per_scan=used),
        page_budget=1,
        emit=Events(),
        router=AgentScriptRouter(critic_flags=["summary[0]"]),
    )
    report = state.report
    assert report is not None and report.critic.ran and not report.critic.revised
    assert report.critic.dropped == ["summary[0]"]
    assert not any(c.text.startswith("Automated checks found problems") for c in report.summary)


# ---- declined issues get one call on the next model; stray JSON tails ------------------


def _declines_lang(fix_on_retry: bool) -> FixScript:
    """Declines the html-has-lang issue on its first try; fixes it on the retry if asked."""

    def script(cid: str, section: str, attempt: int) -> dict[str, Any] | None:
        if not re.search(r"kinds: html-has-lang$", section, re.M):
            return smart_fix(cid, section, attempt)
        if fix_on_retry and "A first attempt declined this issue" in section:
            edit = {"page_index": 0, "selector": "html", "set": {"lang": "en"}}
            return {"cluster_id": cid, "patch_type": "attr", "rationale": "x", "attr_edits": [edit]}
        return None

    return script


def _never(kinds: list[str]) -> bool:
    return False


def _lang_item(state: ScanState) -> Any:
    return next(i for i in state.remediation.values() if "html-has-lang" in i.kinds)


@pytest.mark.browser
@pytest.mark.parametrize("fix_on_retry", [True, False])
async def test_declined_fixable_issue_gets_one_call_on_the_next_model(
    fixture_base_url: str, tool_settings: Settings, fix_on_retry: bool
) -> None:
    router = AgentScriptRouter(fix_script=_declines_lang(fix_on_retry))
    events = Events()
    state = await run_scan(
        f"{fixture_base_url}/05-structure.html",
        settings=flow_settings(tool_settings),
        page_budget=1,
        emit=events,
        router=router,
    )
    lang = _lang_item(state)
    assert lang.decline_retry
    retries = [p for t, _, p in events.items if t == "fix.retry" and p.get("reason") == "declined"]
    assert len(retries) == 1 and lang.cluster_id in retries[0]["cluster_ids"]
    retry_calls = [m for m, p in zip(router.fix_models, router.fix_prompts, strict=True)
                   if "A first attempt declined this issue" in p]  # fmt: skip
    assert retry_calls == ["text|groq/fallback"]  # exactly one call, on the next model
    if fix_on_retry:
        assert lang.status == "verified", lang.reason  # through the Verifier like any fix
        assert lang.last.verification.status == "verified"
    else:
        assert lang.status == "needs_human" and not lang.attempts
        assert lang.reason == "Fix Author: Scripted: needs a script change."
    needs = [p for t, _, p in events.items if t == "fix.needs_human"]
    assert sum(p["cluster_id"] == lang.cluster_id for p in needs) == (0 if fix_on_retry else 1)


@pytest.mark.browser
@pytest.mark.parametrize("why", ["kind_not_listed", "no_fallback_model", "no_budget"])
async def test_declined_issue_is_not_retried(
    fixture_base_url: str, tool_settings: Settings, monkeypatch: pytest.MonkeyPatch, why: str
) -> None:
    over: dict[str, Any] = {}
    if why == "kind_not_listed":
        monkeypatch.setattr("janus.flows.scan_flow.retry_on_decline", _never)
    elif why == "no_fallback_model":
        over["llm_fallback_models"] = []
    router = AgentScriptRouter(fix_script=_declines_lang(True))
    events = Events()
    settings = flow_settings(tool_settings, **over)
    if why == "no_budget":
        # every call up to and including the first Fix Author round, and not one more
        probe = AgentScriptRouter(fix_script=_declines_lang(True))
        await run_scan(f"{fixture_base_url}/05-structure.html", settings=settings,
                       page_budget=1, emit=Events(), router=probe)  # fmt: skip
        first_fix = probe.agents.index("fix_author")
        settings = settings.model_copy(update={"max_llm_requests_per_scan": first_fix + 1})
    state = await run_scan(
        f"{fixture_base_url}/05-structure.html",
        settings=settings,
        page_budget=1,
        emit=events,
        router=router,
    )
    lang = _lang_item(state)
    assert lang.status == "needs_human" and not lang.attempts
    assert not any("A first attempt declined" in p for p in router.fix_prompts)
    assert not any(t == "fix.retry" and p.get("reason") == "declined" for t, _, p in events.items)
    assert any(t == "fix.needs_human" and p["cluster_id"] == lang.cluster_id
               for t, _, p in events.items)  # fmt: skip


@pytest.mark.browser
async def test_rejected_issue_that_is_declined_later_is_not_retried(
    fixture_base_url: str, tool_settings: Settings
) -> None:
    def script(cid: str, section: str, attempt: int) -> dict[str, Any] | None:
        if not re.search(r"kinds: html-has-lang$", section, re.M):
            return smart_fix(cid, section, attempt)
        if attempt == 1:  # a fix that changes nothing the check looks at: rejected
            return {"cluster_id": cid, "patch_type": "attr", "rationale": "no-op",
                    "attr_edits": [{"page_index": 0, "selector": "html",
                                    "set": {"data-x": "1"}}]}  # fmt: skip
        return None

    router = AgentScriptRouter(fix_script=script)
    events = Events()
    state = await run_scan(
        f"{fixture_base_url}/05-structure.html",
        settings=flow_settings(tool_settings),
        page_budget=1,
        emit=events,
        router=router,
    )
    lang = _lang_item(state)
    assert lang.attempts and not lang.decline_retry
    assert lang.status == "needs_human"
    retried = [c for t, _, p in events.items if t == "fix.retry" and p.get("reason") == "declined"
               for c in p["cluster_ids"]]  # fmt: skip
    assert lang.cluster_id not in retried


@pytest.mark.browser
async def test_stray_json_tail_is_ignored_and_fixes_are_still_verified(
    fixture_base_url: str, tool_settings: Settings
) -> None:
    router = AgentScriptRouter(fix_tail='],"cannot_fix":[]}')
    events = Events()
    state = await run_scan(
        f"{fixture_base_url}/01-form-labels.html",
        settings=flow_settings(tool_settings),
        page_budget=1,
        emit=events,
        router=router,
    )
    tails = [p for t, _, p in events.items if t == "llm.json_tail_ignored"]
    assert tails and all(p["chars"] == len('],"cannot_fix":[]}') for p in tails)
    assert "llm.invalid_output" not in events.types()
    verified = [i for i in state.remediation.values() if i.status == "verified"]
    assert verified and all(i.last and i.last.verification for i in verified)


def with_open_finding(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every fixable issue also holds a finding with no automatic fix (as when the Triage Lead
    merges one in, fixture 17)."""
    import janus.flows.scan_flow as scan_flow
    from janus.models.remediation import FindingOutcome

    real = scan_flow.plan_cluster

    def plan(*args: Any, **kw: Any) -> Any:
        item = real(*args, **kw)
        if item.status == "pending":
            item.untargeted.append(
                FindingOutcome(
                    evidence_id=f"{item.cluster_id}:open", kind="label-title-only",
                    page_index=0, status="not_attempted", reason="no automatic fix yet",
                )
            )  # fmt: skip
        return item

    monkeypatch.setattr(scan_flow, "plan_cluster", plan)


async def test_verified_fix_with_an_open_finding_is_partly_fixed(
    fixture_base_url: str, tool_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_open_finding(monkeypatch)
    events = Events()
    state = await run_scan(
        f"{fixture_base_url}/01-form-labels.html",
        settings=flow_settings(tool_settings),
        page_budget=1,
        emit=events,
        router=AgentScriptRouter(),
    )
    partly = [i for i in state.remediation.values() if i.status == "partly_fixed"]
    assert partly and not [i for i in state.remediation.values() if i.status == "verified"]
    for item in partly:
        assert item.reason and "still open: label-title-only: no automatic fix yet" in item.reason
        found = {f.kind: f.status for f in item.findings}
        assert found["label-title-only"] == "not_attempted"
        assert "verified" in found.values()
        assert item.combined_ok is True  # re-audited with the other fixes
    payloads = [p for t, _, p in events.items if t == "fix.partly_fixed"]
    assert {p["cluster_id"] for p in payloads} == {i.cluster_id for i in partly}
    assert all(p["open_kinds"] == ["label-title-only"] for p in payloads)
    assert state.final_audit and state.final_audit.ran and state.score_after is not None
    report = state.report
    assert report is not None
    issues = {i.cluster_id: i for i in report.issues}
    assert {issues[i.cluster_id].status for i in partly} == {"partly_fixed"}
    assert {f.cluster_id for f in report.verified_fixes} >= {i.cluster_id for i in partly}
    assert {n.cluster_id for n in report.needs_human} >= {i.cluster_id for i in partly}
    assert "PARTLY FIXED" in render_scan(state, max_attempts=3)


async def test_partly_fixed_issue_that_fails_the_combined_reaudit_needs_a_human(
    fixture_base_url: str, tool_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import janus.flows.scan_flow as scan_flow

    with_open_finding(monkeypatch)
    real = scan_flow.reaudit_page

    async def conflicting(load: Any, fixes: Any, **kw: Any) -> Any:
        result = await real(load, fixes, **kw)
        result.failed = {f.cluster_id: "the fixes conflict" for f in fixes}
        return result

    monkeypatch.setattr(scan_flow, "reaudit_page", conflicting)
    state = await run_scan(
        f"{fixture_base_url}/01-form-labels.html",
        settings=flow_settings(tool_settings),
        page_budget=1,
        emit=Events(),
        router=AgentScriptRouter(),
    )
    downgraded = [i for i in state.remediation.values() if i.combined_ok is False]
    assert downgraded and all(i.status == "needs_human" for i in downgraded)
    assert not [i for i in state.remediation.values() if i.status == "partly_fixed"]
    for item in downgraded:
        assert not [f for f in item.findings if f.status == "verified"]
