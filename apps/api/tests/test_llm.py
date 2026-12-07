"""LLM layer: router config, RoutedLLM (fallback, validation retry, budgets), cassettes, ledger.

No network: a scripted fake router, or LiteLLM's own `mock_response`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import BaseModel, ValidationError, ValidationInfo, field_validator

from janus.core.config import Settings
from janus.llm.cassette import Cassette, CassetteMode
from janus.llm.client import (
    RETRY_PROMPT,
    RoutedLLM,
    json_instructions,
    parse_output,
    parse_output_with_tail,
)
from janus.llm.errors import (
    BudgetExceededError,
    CassetteMissError,
    LLMUnavailableError,
    OutputValidationError,
)
from janus.llm.ledger import TokenLedger
from janus.llm.router import LLMConfigError, build_router, chains, group_name
from tests.llm_fakes import Events, FakeRouter, model_response


class Verdict(BaseModel):
    label: str
    score: int

    @field_validator("label")
    @classmethod
    def _known(cls, value: str, info: ValidationInfo) -> str:
        ctx: dict[str, Any] = info.context or {}
        allowed: set[str] | None = ctx.get("allowed")
        if allowed is not None and value not in allowed:
            raise ValueError(f"label must be one of {sorted(allowed)}")
        return value


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "llm_primary_model": "gemini/primary",
        "llm_fallback_models": ["groq/fallback"],
        "llm_num_retries": 0,
        "llm_rate_limit_retries": 0,
        "llm_cooldown_s": 0.1,
        "llm_max_concurrency": 2,
    }
    return Settings(_env_file=None, **(base | overrides))  # pyright: ignore[reportCallIssue]


def _llm(
    router: Any,
    *,
    settings: Settings | None = None,
    ledger: TokenLedger | None = None,
    cassette: Cassette | None = None,
    events: Events | None = None,
) -> RoutedLLM:
    return RoutedLLM(
        router=router,
        settings=settings or _settings(),
        ledger=ledger or TokenLedger(max_tokens=None, max_seconds=None),
        scan_id="scan-1",
        cassette=cassette,
        emit=events or Events(),
    )


MSGS = [{"role": "user", "content": "Judge a kayak."}]
GOOD = '{"label": "ok", "score": 3}'


# ---- router config ---------------------------------------------------------------------


def test_chains_from_settings() -> None:
    s = _settings(llm_fallback_models=["groq/llama-3.3-70b-versatile", "gemini/gemini-2.5-flash"])
    c = chains(s)
    assert c["text"] == [
        "gemini/primary",
        "groq/llama-3.3-70b-versatile",
        "gemini/gemini-2.5-flash",
    ]
    # vision falls back only to models LiteLLM knows can see
    assert c["vision"] == ["gemini/primary", "gemini/gemini-2.5-flash"]


def test_chains_explicit_vision_and_dedupe() -> None:
    s = _settings(
        llm_fallback_models=["groq/fallback", "gemini/primary", "groq/fallback"],
        llm_vision_model="gemini/vision",
        llm_vision_fallback_models=["openrouter/some/vision-model"],
    )
    c = chains(s)
    assert c["text"] == ["gemini/primary", "groq/fallback"]
    assert c["vision"] == ["gemini/vision", "openrouter/some/vision-model"]


def test_chains_require_primary() -> None:
    with pytest.raises(LLMConfigError):
        chains(_settings(llm_primary_model=""))


def test_build_router_groups_and_fallbacks() -> None:
    router = build_router(_settings())
    model_list = cast(list[dict[str, Any]], router.model_list)  # pyright: ignore[reportUnknownMemberType]
    names = sorted({str(d["model_name"]) for d in model_list})
    assert names == ["text|gemini/primary", "text|groq/fallback", "vision|gemini/primary"]
    fallbacks = cast(list[dict[str, list[str]]], router.fallbacks or [])  # pyright: ignore[reportUnknownMemberType]
    assert {"text|gemini/primary": ["text|groq/fallback"]} in fallbacks


def test_env_csv_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PRIMARY_MODEL", "gemini/a")
    monkeypatch.setenv("LLM_FALLBACK_MODELS", "groq/b, openrouter/c/d ,")
    monkeypatch.setenv("LLM_CASSETTE_MODE", "record_missing")
    s = Settings(_env_file=None)  # pyright: ignore[reportCallIssue]
    assert s.llm_fallback_models == ["groq/b", "openrouter/c/d"]
    assert s.llm_cassette_mode == "record_missing"


# ---- real LiteLLM Router with mock responses -------------------------------------------


async def test_rate_limited_primary_falls_back() -> None:
    settings = _settings()
    router = build_router(
        settings,
        extra_params={
            "gemini/primary": {"mock_response": "litellm.RateLimitError"},
            "groq/fallback": {"mock_response": GOOD},
        },
    )
    events = Events()
    llm = _llm(router, settings=settings, events=events)
    result = await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
    assert result.value == Verdict(label="ok", score=3)
    assert result.fallback and result.provider == "groq" and result.served_model == "groq/fallback"
    assert ("llm.fallback", "judge") in [(t, a) for t, a, _ in events.items]
    snap = llm.ledger.snapshot()
    assert snap.by_provider["groq"].requests == 1 and "gemini" not in snap.by_provider
    assert snap.total.total_tokens > 0  # LiteLLM mock usage is counted


async def test_all_providers_failing_raises_unavailable() -> None:
    settings = _settings()
    router = build_router(
        settings,
        extra_params={
            "gemini/primary": {"mock_response": "litellm.RateLimitError"},
            "groq/fallback": {"mock_response": "litellm.InternalServerError"},
        },
    )
    events = Events()
    llm = _llm(router, settings=settings, events=events)
    with pytest.raises(LLMUnavailableError) as info:
        await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
    assert info.value.agent == "judge"
    assert events.types() == ["llm.unavailable"]
    assert llm.ledger.snapshot().total.failures == 1


# ---- RoutedLLM behaviour (scripted router) ---------------------------------------------


async def test_request_shape() -> None:
    router = FakeRouter(model_response(GOOD))
    await _llm(router).complete(agent="judge", messages=MSGS, response_model=Verdict)
    call = router.calls[0]
    assert call["model"] == "text|gemini/primary"
    assert call["response_format"] == {"type": "json_object"}
    assert call["drop_params"] is True
    assert call["metadata"] == {"scan_id": "scan-1", "agent": "judge"}


async def test_vision_family_uses_vision_group() -> None:
    router = FakeRouter(model_response(GOOD))
    await _llm(router).complete(
        agent="vision", messages=MSGS, response_model=Verdict, family="vision"
    )
    assert router.calls[0]["model"] == group_name("vision", "gemini/primary")


async def test_invalid_output_retries_once_with_error() -> None:
    router = FakeRouter(model_response('{"label": "ok"}'), model_response(GOOD))
    events = Events()
    llm = _llm(router, events=events)
    result = await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
    assert result.attempts == 2 and result.value.score == 3
    retry_msgs = router.calls[1]["messages"]
    assert retry_msgs[-2] == {"role": "assistant", "content": '{"label": "ok"}'}
    assert retry_msgs[-1]["content"].startswith(RETRY_PROMPT.split("{error}")[0])
    assert "score" in retry_msgs[-1]["content"]
    assert events.types() == ["llm.invalid_output"]
    assert llm.ledger.snapshot().by_agent["judge"].requests == 2


async def test_invalid_twice_raises() -> None:
    router = FakeRouter(model_response("not json"), model_response('{"label": 1}'))
    with pytest.raises(OutputValidationError):
        await _llm(router).complete(agent="judge", messages=MSGS, response_model=Verdict)
    assert len(router.calls) == 2


async def test_validation_context_is_applied() -> None:
    router = FakeRouter(model_response('{"label": "made-up", "score": 1}'), model_response(GOOD))
    result = await _llm(router).complete(
        agent="judge", messages=MSGS, response_model=Verdict, context={"allowed": {"ok"}}
    )
    assert result.attempts == 2
    assert "label must be one of ['ok']" in router.calls[1]["messages"][-1]["content"]


def test_parse_output_tolerates_fences_and_prose() -> None:
    assert parse_output('```json\n{"label": "a", "score": 1}\n```', Verdict).label == "a"
    assert parse_output('Sure! {"label": "b", "score": 2} Hope that helps', Verdict).score == 2
    with pytest.raises(ValueError, match="no JSON"):
        parse_output("nothing here", Verdict)


def test_json_instructions_embed_schema() -> None:
    text = json_instructions(Verdict)
    assert '"label"' in text and '"score"' in text and "JSON Schema" in text


# ---- budgets ---------------------------------------------------------------------------


async def test_token_budget_blocks_next_call() -> None:
    router = FakeRouter(model_response(GOOD, tokens=(20, 10)), model_response(GOOD))
    llm = _llm(router, ledger=TokenLedger(max_tokens=25, max_seconds=None))
    await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
    with pytest.raises(BudgetExceededError) as info:
        await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
    assert info.value.kind == "tokens" and len(router.calls) == 1


async def test_time_budget() -> None:
    now = [0.0]
    ledger = TokenLedger(max_tokens=None, max_seconds=5, clock=lambda: now[0])
    ledger.check()
    now[0] = 5.0
    with pytest.raises(BudgetExceededError) as info:
        ledger.check()
    assert info.value.kind == "time"


async def test_request_budget_counts_failures_and_retries() -> None:
    ledger = TokenLedger(max_tokens=None, max_seconds=None, max_requests=3)
    assert ledger.requests_left() == 3
    ledger.record(agent="a", provider="p", model="p/m", prompt_tokens=1, completion_tokens=1)
    ledger.record_failure(agent="a")
    assert ledger.requests == 2 and ledger.requests_left() == 1
    ledger.check()
    ledger.record(agent="a", provider="p", model="p/m", prompt_tokens=1, completion_tokens=1)
    with pytest.raises(BudgetExceededError) as info:
        ledger.check()
    assert info.value.kind == "requests"
    assert TokenLedger(max_tokens=None, max_seconds=None).requests_left() is None


def test_ledger_breakdowns() -> None:
    ledger = TokenLedger(max_tokens=None, max_seconds=None)
    ledger.record(
        agent="a", provider="gemini", model="gemini/x", prompt_tokens=10, completion_tokens=2
    )
    ledger.record(agent="b", provider="groq", model="groq/y", prompt_tokens=5, completion_tokens=1)
    ledger.record(
        agent="a",
        provider="gemini",
        model="gemini/x",
        prompt_tokens=1,
        completion_tokens=1,
        replayed=True,
    )
    ledger.record_failure(agent="b")
    snap = ledger.snapshot()
    assert snap.total.requests == 3 and snap.total.total_tokens == 20 and snap.total.failures == 1
    assert snap.by_agent["a"].requests == 2 and snap.by_agent["a"].replayed == 1
    assert snap.by_provider["groq"].total_tokens == 6
    assert snap.by_model["gemini/x"].prompt_tokens == 11


# ---- cassettes -------------------------------------------------------------------------


def _cassette(tmp_path: Path, mode: CassetteMode, origin: str = "") -> Cassette:
    c = Cassette(tmp_path, mode)
    c.add_replacement(origin, "<origin>")
    return c


def _recorded(directory: Path, agent: str) -> list[str]:
    return [f.read_text(encoding="utf-8") for f in sorted(directory.glob(f"{agent}/*.json"))]


class NoRouter:
    async def acompletion(self, **kw: Any) -> Any:
        raise AssertionError("replay must not call the router")


async def test_record_then_replay(tmp_path: Path) -> None:
    recorder = _llm(
        FakeRouter(model_response(GOOD, tokens=(7, 3))),
        cassette=_cassette(tmp_path, "record_missing"),
    )
    first = await recorder.complete(agent="judge", messages=MSGS, response_model=Verdict)
    assert not first.replayed
    files = _recorded(tmp_path, "judge")
    assert len(files) == 1 and "Judge a kayak." in files[0]

    replayer = _llm(NoRouter(), cassette=_cassette(tmp_path, "replay"))
    again = await replayer.complete(agent="judge", messages=MSGS, response_model=Verdict)
    assert again.replayed and again.value == first.value
    snap = replayer.ledger.snapshot()
    assert snap.total.replayed == 1 and snap.total.total_tokens == 10


async def test_record_missing_only_calls_on_miss(tmp_path: Path) -> None:
    router = FakeRouter(model_response(GOOD))
    cassette = _cassette(tmp_path, "record_missing")
    llm = _llm(router, cassette=cassette)
    await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
    await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
    assert len(router.calls) == 1


async def test_replay_miss_names_agent_and_key(tmp_path: Path) -> None:
    with pytest.raises(CassetteMissError, match="judge: no cassette") as info:
        await _llm(NoRouter(), cassette=_cassette(tmp_path, "replay")).complete(
            agent="judge", messages=MSGS, response_model=Verdict
        )
    assert len(info.value.key) == 64


async def test_record_mode_overwrites(tmp_path: Path) -> None:
    router = FakeRouter(model_response(GOOD), model_response('{"label": "new", "score": 9}'))
    cassette = _cassette(tmp_path, "record")
    llm = _llm(router, cassette=cassette)
    await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
    await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
    assert len(router.calls) == 2
    replayed = await _llm(NoRouter(), cassette=_cassette(tmp_path, "replay")).complete(
        agent="judge", messages=MSGS, response_model=Verdict
    )
    assert replayed.value.label == "new"


def test_cassette_key_normalization(tmp_path: Path) -> None:
    def msgs(origin: str, uid: str, ts: str, img: str) -> list[dict[str, Any]]:
        return [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": f"Page {origin}/site/index.html scan {uid} at {ts}"},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img}"}},
                ],
            }
        ]

    a = _cassette(tmp_path, "replay", origin="http://fixtures:8080")
    b = _cassette(tmp_path, "replay", origin="http://127.0.0.1:54321")
    key_a = a.key(
        agent="v",
        family="vision",
        messages=msgs(
            "http://fixtures:8080",
            "0b5b3c8e-1f2a-4c1e-9d55-6a7b8c9d0e1f",
            "2026-12-01T10:00:00Z",
            "AAAA",
        ),
        response_model=Verdict,
    )
    key_b = b.key(
        agent="v",
        family="vision",
        messages=msgs(
            "http://127.0.0.1:54321",
            "11111111-2222-3333-4444-555555555555",
            "2026-12-02T11:22:33.5+00:00",
            "BBBB",
        ),
        response_model=Verdict,
    )
    assert key_a == key_b
    other = a.key(agent="v", family="text", messages=MSGS, response_model=Verdict)
    assert other != key_a


async def test_replayed_response_urls_follow_the_current_origin(tmp_path: Path) -> None:
    reply = '{"label": "see http://fixtures:8080/a.html", "score": 1}'
    rec = _cassette(tmp_path, "record_missing", origin="http://fixtures:8080")
    msgs = [{"role": "user", "content": "Page http://fixtures:8080/a.html"}]
    await _llm(FakeRouter(model_response(reply)), cassette=rec).complete(
        agent="judge", messages=msgs, response_model=Verdict
    )
    stored = _recorded(tmp_path, "judge")[0]
    assert "fixtures:8080" not in stored and "<origin>/a.html" in stored

    play = _cassette(tmp_path, "replay", origin="http://127.0.0.1:5555")
    msgs2 = [{"role": "user", "content": "Page http://127.0.0.1:5555/a.html"}]
    result = await _llm(NoRouter(), cassette=play).complete(
        agent="judge", messages=msgs2, response_model=Verdict
    )
    assert result.value.label == "see http://127.0.0.1:5555/a.html"


# ---- stray tail after a complete JSON object; the next model in the chain ---------------

STRAY = '],"cannot_fix":[]}'


def test_complete_object_with_stray_tail_parses() -> None:
    value, tail = parse_output_with_tail('{"label": "a", "score": 1}' + STRAY, Verdict)
    assert (value.label, value.score, tail) == ("a", 1, len(STRAY))
    assert parse_output_with_tail(GOOD, Verdict)[1] == 0


@pytest.mark.parametrize(
    "text",
    [
        '{"label": "a", "score": 1',  # incomplete: no bracket is ever added
        '{"label": "a", "score": }' + STRAY,  # invalid before the tail
        '[{"label": "a", "score": 1}]' + STRAY,  # not an object first
        '{"label": "a", "score": 1,}',  # other JSON errors are not tolerated
    ],
)
def test_incomplete_or_invalid_json_still_fails(text: str) -> None:
    with pytest.raises(ValueError):
        parse_output_with_tail(text, Verdict)


def test_complete_object_that_breaks_the_schema_still_fails() -> None:
    with pytest.raises(ValidationError):
        parse_output_with_tail('{"label": "a"}' + STRAY, Verdict)


async def test_stray_tail_is_logged_and_needs_no_retry() -> None:
    router = FakeRouter(model_response('{"label": "ok", "score": 3}' + STRAY))
    events = Events()
    llm = _llm(router, events=events)
    result = await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
    assert result.attempts == 1 and result.value.score == 3
    assert events.items == [("llm.json_tail_ignored", "judge", {"attempt": 1, "chars": len(STRAY)})]
    assert llm.ledger.requests == 1


async def test_stray_tail_after_an_object_that_breaks_the_schema_retries() -> None:
    router = FakeRouter(model_response('{"label": "ok"}' + STRAY), model_response(GOOD))
    events = Events()
    result = await _llm(router, events=events).complete(
        agent="judge", messages=MSGS, response_model=Verdict
    )
    assert result.attempts == 2
    assert events.types() == ["llm.invalid_output"]


async def test_skip_primary_goes_to_the_next_model_and_is_counted() -> None:
    router = FakeRouter(model_response(GOOD, model="groq/fallback"))
    ledger = TokenLedger(max_tokens=None, max_seconds=None, max_requests=5)
    llm = _llm(router, ledger=ledger)
    assert llm.has_live_fallback()
    result = await llm.complete(
        agent="judge", messages=MSGS, response_model=Verdict, skip_primary=True, max_attempts=1
    )
    assert router.calls[0]["model"] == "text|groq/fallback"
    assert result.fallback and ledger.requests == 1


async def test_skip_primary_without_a_live_fallback_sends_nothing() -> None:
    router = FakeRouter()
    ledger = TokenLedger(max_tokens=None, max_seconds=None, max_requests=5)
    llm = _llm(router, settings=_settings(llm_fallback_models=[]), ledger=ledger)
    assert not llm.has_live_fallback()
    with pytest.raises(LLMUnavailableError):
        await llm.complete(agent="judge", messages=MSGS, response_model=Verdict, skip_primary=True)
    assert router.calls == [] and ledger.requests == 0


async def test_skip_primary_respects_the_request_budget() -> None:
    router = FakeRouter(model_response(GOOD))
    ledger = TokenLedger(max_tokens=None, max_seconds=None, max_requests=1)
    llm = _llm(router, ledger=ledger)
    await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
    with pytest.raises(BudgetExceededError):
        await llm.complete(agent="judge", messages=MSGS, response_model=Verdict, skip_primary=True)
    assert len(router.calls) == 1
