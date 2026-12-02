"""Replay the real LLM recordings in evals/cassettes through the full ScanFlow (no network).

Recorded 2026-12-02 against the compose fixture servers (see docs/DECISIONS.md). Request keys
mask the origin, so the same prompts replay against the test server's ephemeral port. If a
prompt changes (agent YAML, evidence digest, tool output), these tests fail with a
CassetteMissError naming the agent: re-record with LLM_CASSETTE_MODE=record_missing.
"""

from __future__ import annotations

from typing import Any

import pytest

from curbcut.core.config import Settings
from curbcut.flows.run import run_scan
from curbcut.models.scan import ScanState
from tests.llm_fakes import Events


class NoNetworkRouter:
    async def acompletion(self, **kw: Any) -> Any:
        raise AssertionError(f"replay must not call a provider (agent {kw.get('metadata')})")


def _replay_settings(tool_settings: Settings) -> Settings:
    if not any(Settings().llm_cassette_dir.glob("*/*.json")):  # pyright: ignore[reportCallIssue]
        pytest.skip("no recorded cassettes")
    return tool_settings.model_copy(
        update={
            "llm_primary_model": "gemini/recorded",
            "llm_cassette_mode": "replay",
            "llm_cassette_dir": Settings().llm_cassette_dir,  # pyright: ignore[reportCallIssue]
        }
    )


def _assert_replayed(state: ScanState) -> None:
    assert not state.ai_unavailable and not state.agent_failures
    assert state.usage is not None
    assert state.usage.total.requests == state.usage.total.replayed > 0
    assert state.clusters and all(c.origin == "auditor" for c in state.clusters)
    assert state.triaged and all(t.origin == "triage_lead" for t in state.triaged)


@pytest.mark.browser
async def test_replay_fixture04_vision(fixture_base_url: str, tool_settings: Settings) -> None:
    state = await run_scan(
        f"{fixture_base_url}/04-div-button-images.html",
        settings=_replay_settings(tool_settings),
        page_budget=1,
        emit=Events(),
        router=NoNetworkRouter(),
        fix=False,  # Milestone 2 recordings: detection only
    )
    _assert_replayed(state)
    vision = {e.selectors[0]: e.kind for e in state.pages[0].evidence if e.source == "vision"}
    # seeded f04-img-filename-alt and f04-img-generic-alt (fixtures/expected.yaml)
    assert vision.get("#filename-alt") == "alt_not_descriptive"
    assert vision.get("#generic-alt") == "alt_not_descriptive"


@pytest.mark.browser
async def test_replay_site_crawl_planner(site_base_url: str, tool_settings: Settings) -> None:
    state = await run_scan(
        f"{site_base_url}/index.html",
        settings=_replay_settings(tool_settings),
        page_budget=2,
        emit=Events(),
        router=NoNetworkRouter(),
        fix=False,  # Milestone 2 recordings: detection only
    )
    _assert_replayed(state)
    assert state.plan_origin == "crawl_planner"
    assert [p.url for p in state.pages] == [f"{site_base_url}/", f"{site_base_url}/contact.html"]


@pytest.mark.browser
@pytest.mark.parametrize("page", ["01-form-labels.html", "03-focus-trap-modal.html"])
async def test_replay_fixture_pages(
    fixture_base_url: str, tool_settings: Settings, page: str
) -> None:
    state = await run_scan(
        f"{fixture_base_url}/{page}",
        settings=_replay_settings(tool_settings),
        page_budget=1,
        emit=Events(),
        router=NoNetworkRouter(),
        fix=False,  # Milestone 2 recordings: detection only
    )
    _assert_replayed(state)
    if page.startswith("03"):
        assert any("2.1.2" in c.wcag_sc for c in state.clusters)  # focus trap
