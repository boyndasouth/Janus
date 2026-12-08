"""No event and no share-readable field ever carries exception text (SPEC §10, CLAUDE.md).

Every failure site gets an exception whose message is a fake traceback with a secret
(`tests/leaks.LEAKY_MESSAGE`). The scans run once per module; the tests then check that:
- no event payload matches a leak pattern, and every type is a registered one;
- the data persisted for share-link readers (report body, cluster details, verification
  reasons, page reasons) matches none either;
- every registered event type was seen in some scenario, so a new type must be covered here;
- the secret did reach the server log (details are logged, not dropped).
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, cast

import httpx
import openai
import pytest
import pytest_asyncio
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from janus.core.config import Settings
from janus.core.events import EVENT_TYPES
from janus.core.persist import PostgresRecorder, cluster_detail
from janus.flows.run import run_scan
from janus.llm.errors import CassetteMissError
from janus.llm.quota import WATCHER
from janus.models.scan import ScanState
from tests.leaks import LEAKY_MESSAGE, leaks
from tests.llm_fakes import Events, model_response
from tests.test_persist import BrokenPool
from tests.test_scan_flow import (
    AgentScriptRouter,
    QuotaRouter,
    flow_settings,
    ineffective,
    quota_settings,
    smart_fix,
    with_open_finding,
)

pytestmark = pytest.mark.browser


class PickyRouter(AgentScriptRouter):
    """AgentScriptRouter, except the named agents raise or reply with the given text."""

    def __init__(self, bad: dict[str, Exception | str], **kw: Any) -> None:
        super().__init__(**kw)
        self.bad = bad

    async def acompletion(self, *, model: str, messages: list[dict[str, Any]], **kw: Any) -> Any:
        agent = kw["metadata"]["agent"]
        reply = self.bad.get(agent)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, str):
            return model_response(reply)
        return await super().acompletion(model=model, messages=messages, **kw)


def _raise(exc: Exception) -> Callable[..., Any]:
    def boom(*_: Any, **__: Any) -> Any:
        raise exc

    return boom


def _araise(exc: Exception) -> Callable[..., Awaitable[Any]]:
    async def boom(*_: Any, **__: Any) -> Any:
        raise exc

    return boom


def _retry_then_fix(cid: str, section: str, attempt: int) -> dict[str, Any] | None:
    return ineffective(cid, section, attempt) if attempt == 1 else smart_fix(cid, section, attempt)


@dataclass
class Outcome:
    name: str
    events: Events
    state: ScanState | None
    raised: BaseException | None = None


@dataclass
class Results:
    outcomes: list[Outcome] = field(default_factory=list[Outcome])
    logs: list[str] = field(default_factory=list[str])


class _Logs(logging.Handler):
    def __init__(self, sink: list[str]) -> None:
        super().__init__(logging.INFO)
        self.sink = sink

    def emit(self, record: logging.LogRecord) -> None:
        self.sink.append(record.getMessage())


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def results(fixture_base_url: str, tool_settings: Settings) -> AsyncIterator[Results]:
    out = Results()
    handler = _Logs(out.logs)
    logging.getLogger("janus").addHandler(handler)
    f01 = f"{fixture_base_url}/01-form-labels.html"
    f04 = f"{fixture_base_url}/04-div-button-images.html"
    base = flow_settings(tool_settings)
    mp = pytest.MonkeyPatch()

    async def scan(name: str, url: str, settings: Settings = base, **kw: Any) -> None:
        events = Events()
        state: ScanState | None = None
        raised: BaseException | None = None
        try:
            state = await run_scan(url, settings=settings, page_budget=1, emit=events, **kw)
        except Exception as exc:  # scenarios that fail the scan on purpose
            raised = exc
        out.outcomes.append(Outcome(name, events, state, raised))
        mp.undo()

    try:
        # detection tools fail (one per specialist); the scan carries on without them
        mp.setattr("janus.flows.scan_flow.run_axe", _araise(PlaywrightError(LEAKY_MESSAGE)))
        mp.setattr(
            "janus.flows.scan_flow.aria_snapshot", _araise(httpx.ConnectError(LEAKY_MESSAGE))
        )
        mp.setattr("janus.flows.scan_flow.capture_images", _araise(TimeoutError(LEAKY_MESSAGE)))
        await scan("tools", f04, router=AgentScriptRouter())

        # the page never loads: not audited, partial
        mp.setattr("janus.flows.scan_flow.open_page", _raise(PlaywrightTimeoutError(LEAKY_MESSAGE)))
        await scan("page_load", f04, use_llm=False)

        # element snapshots for the Fix Author fail
        mp.setattr(
            "janus.flows.scan_flow.element_snapshots", _araise(PlaywrightError(LEAKY_MESSAGE))
        )
        await scan("snapshots", f01, router=AgentScriptRouter())

        # verification cannot load the page
        mp.setattr("janus.tools.verify.retest_page", _araise(PlaywrightError(LEAKY_MESSAGE)))
        await scan("verify", f01, router=AgentScriptRouter())

        # a rejected fix is retried and verified; the combined re-audit fails; the critic flags
        # a claim and the report is revised
        mp.setattr("janus.flows.scan_flow.reaudit_page", _araise(PlaywrightError(LEAKY_MESSAGE)))
        await scan(
            "retry_reaudit_revision",
            f01,
            router=AgentScriptRouter(fix_script=_retry_then_fix, critic_flags=["summary[0]"]),
        )

        # a verified fix leaves a finding with no automatic fix: the issue is partly fixed
        with_open_finding(mp)
        await scan("partly_fixed", f01, router=AgentScriptRouter())

        # every provider down
        down = openai.APIConnectionError(
            message=LEAKY_MESSAGE, request=httpx.Request("POST", "https://llm.invalid/")
        )
        await scan("llm_down", f04, router=AgentScriptRouter(fail_with=down))

        # invalid output: the Fix Author twice, then the Compliance Reporter
        bad_json = json.dumps({"fixes": LEAKY_MESSAGE, "cannot_fix": LEAKY_MESSAGE})
        await scan(
            "invalid_output",
            f01,
            router=PickyRouter({"fix_author": bad_json, "compliance_reporter": LEAKY_MESSAGE}),
        )

        # the Fix Author's JSON object is followed by stray text: only its length is reported
        await scan(
            "json_tail", f01, router=AgentScriptRouter(fix_tail=f'],"x":"{LEAKY_MESSAGE}"}}')
        )

        # the critic fails, then a wording bug makes the report fail the honesty gate
        import janus.flows.scan_flow as scan_flow

        real = scan_flow.assemble

        def leaky(*args: Any, **kw: Any) -> Any:
            return real(*args, **kw).model_copy(
                update={"origin_note": f"now fully accessible {LEAKY_MESSAGE}"}
            )

        mp.setattr(scan_flow, "assemble", leaky)
        await scan(
            "critic_and_withheld", f04, router=PickyRouter({"honesty_critic": LEAKY_MESSAGE})
        )

        # the primary provider is out of daily quota: fallbacks serve the rest
        WATCHER.clear()
        quota = quota_settings(tool_settings)
        await scan("quota", f04, settings=quota, router=QuotaRouter(quota, {"gemini"}))
        WATCHER.clear()

        # token budget: partial results, remediation stopped
        await scan(
            "budget",
            f01,
            settings=flow_settings(
                tool_settings, max_tokens_per_scan=1, page_collection_parallelism=1
            ),
            router=AgentScriptRouter(),
        )

        # replay mode without a recording: the agent fails and the scan fails
        miss = CassetteMissError("keyboard_navigator", "f" * 64, "/evals/cassettes/k/x.json")
        await scan("cassette_miss", f04, router=AgentScriptRouter(fail_with=miss))

        # the browser cannot start (scan.failed), and progress cannot be saved (persist.failed)
        mp.setattr("janus.flows.run.launch_browser", _raise(RuntimeError(LEAKY_MESSAGE)))
        await scan("scan_failed", f04, use_llm=False)
        events = Events()
        recorder = PostgresRecorder(cast(Any, BrokenPool()), emit=events)
        state = await run_scan(
            f04, settings=base, page_budget=1, emit=events, use_llm=False, recorder=recorder
        )
        out.outcomes.append(Outcome("persist_failed", events, state))
        yield out
    finally:
        mp.undo()
        WATCHER.clear()
        logging.getLogger("janus").removeHandler(handler)


def _persisted(state: ScanState) -> str:
    """What share-link readers can see of a scan, as text (mirrors core/persist.py)."""
    parts: list[Any] = []
    if state.report is not None:
        parts.append(state.report.model_dump(mode="json"))
    triaged = {t.cluster_id: t for t in state.triaged}
    for c in state.clusters:
        parts.append(cluster_detail(c, triaged.get(c.id), state.remediation.get(c.id)))
    for item in state.remediation.values():
        for attempt in item.attempts:
            if attempt.verification is not None:
                parts.append(attempt.verification.model_dump(mode="json"))
    parts += [p.not_audited_reason for p in state.pages]
    return json.dumps(parts)


async def test_events_never_carry_exception_text(results: Results) -> None:
    found: list[str] = []
    for o in results.outcomes:
        for type_, agent, payload in o.events.items:
            assert type_ in EVENT_TYPES, f"{o.name}: unregistered event type {type_}"
            if hit := leaks(json.dumps(payload)):
                found.append(f"{o.name}: {type_} ({agent}) {hit}: {payload}")
    assert not found, "\n".join(found)


async def test_failures_use_codes(results: Results) -> None:
    by_type: dict[str, list[dict[str, Any]]] = {}
    for o in results.outcomes:
        for type_, _, payload in o.events.items:
            by_type.setdefault(type_, []).append(payload)
    coded = ("tool.failed", "agent.failed", "llm.unavailable", "ai.unavailable",
             "scan.failed", "persist.failed", "report.withheld", "page.not_audited")  # fmt: skip
    for type_ in coded:
        assert by_type.get(type_), type_
        for payload in by_type[type_]:
            assert payload["code"] and payload["message"], (type_, payload)
            assert "error" not in payload and "error_type" not in payload, (type_, payload)
    assert {p["code"] for p in by_type["agent.failed"]} >= {
        "llm_unavailable", "invalid_output", "cassette_miss"
    }  # fmt: skip
    for audit in by_type["audit.final"]:
        for err in audit["errors"]:
            assert set(err) == {"page", "code", "message"}
    assert any(audit["errors"] for audit in by_type["audit.final"])
    assert all("message" not in p for p in by_type["provider.exhausted"])


async def test_share_readable_fields_never_carry_exception_text(results: Results) -> None:
    found = [
        f"{o.name}: {hit}"
        for o in results.outcomes
        if o.state is not None and (hit := leaks(_persisted(o.state)))
    ]
    assert not found, found
    verify = next(o for o in results.outcomes if o.name == "verify").state
    assert verify is not None
    reasons = [
        a.verification.reason
        for i in verify.remediation.values()
        for a in i.attempts
        if a.verification is not None
    ]
    assert any("verification could not run" in r for r in reasons), reasons


async def test_every_event_type_is_covered(results: Results) -> None:
    seen = {t for o in results.outcomes for t in o.events.types()}
    assert EVENT_TYPES - seen == set(), "event types no scenario emitted"


async def test_details_reach_the_server_log(results: Results) -> None:
    assert any("hunter2" in line for line in results.logs)
    failed = [o.name for o in results.outcomes if o.raised is not None]
    assert sorted(failed) == ["cassette_miss", "scan_failed"]
