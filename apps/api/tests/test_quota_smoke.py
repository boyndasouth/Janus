"""Daily-quota detection and the 1-token model smoke check (no network)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast

import pytest

from janus.core.config import Settings
from janus.llm.client import CompletionRouter, RoutedLLM
from janus.llm.errors import LLMUnavailableError, QuotaExhaustedError
from janus.llm.ledger import TokenLedger
from janus.llm.quota import QuotaWatcher, install_watcher, is_daily_quota_error, next_reset
from janus.llm.router import build_router
from janus.llm.smoke import check_models, render_checks
from tests.llm_fakes import Events, FakeRouter, model_response
from tests.test_llm import GOOD, MSGS, Verdict


def _settings(**over: Any) -> Settings:
    base: dict[str, Any] = {
        "llm_primary_model": "gemini/primary",
        "llm_fallback_models": ["groq/fallback"],
        "llm_vision_fallback_models": ["openrouter/v/vision:free"],
        "llm_num_retries": 0,
        "llm_rate_limit_retries": 0,
        "llm_cooldown_s": 0.1,
    }
    return Settings(_env_file=None, **(base | over))  # pyright: ignore[reportCallIssue]


@pytest.mark.parametrize(
    ("message", "daily"),
    [
        (
            "RESOURCE_EXHAUSTED: Quota exceeded for metric "
            "GenerateRequestsPerDayPerProjectPerModel",
            True,
        ),
        (
            "Rate limit reached for model in organization on requests per day (RPD): Limit 1000",
            True,
        ),
        ("Rate limit reached ... on tokens per day (TPD)", True),
        ("Rate limit exceeded: free-models-per-day. Add credits to unlock more", True),
        ("Rate limit reached ... on requests per minute (RPM): Limit 30", False),
        ("429 Too Many Requests", False),
    ],
)
def test_daily_quota_classifier(message: str, daily: bool) -> None:
    assert is_daily_quota_error(message) is daily


def test_model_settings_are_stripped() -> None:
    s = _settings(llm_primary_model=" gemini/a ", llm_vision_model=" gemini/b")
    assert s.llm_primary_model == "gemini/a" and s.llm_vision_model == "gemini/b"


def _llm(router: Any, watcher: QuotaWatcher, events: Events | None = None) -> RoutedLLM:
    return RoutedLLM(
        router=router,
        settings=_settings(),
        ledger=TokenLedger(max_tokens=None, max_seconds=None),
        scan_id="s",
        emit=events or Events(),
        watcher=watcher,
    )


def _daily(provider: str = "") -> Exception:
    import httpx
    import openai

    request = httpx.Request("POST", "https://llm.invalid/")
    err = openai.RateLimitError(
        "Rate limit exceeded: free-models-per-day. Add credits to unlock more",
        response=httpx.Response(429, request=request),
        body=None,
    )
    if provider:
        err.llm_provider = provider  # pyright: ignore[reportAttributeAccessIssue]
    return err


async def test_one_exhausted_provider_continues_on_the_rest() -> None:
    watcher = QuotaWatcher()
    events = Events()
    router = FakeRouter(_daily("gemini"), model_response(GOOD, model="groq/fallback"))
    llm = _llm(router, watcher, events)
    # the router itself failed (as if its fallbacks also failed): this call is unavailable,
    # but the scan is not stopped
    with pytest.raises(LLMUnavailableError) as info:
        await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
    assert not isinstance(info.value, QuotaExhaustedError)
    assert set(watcher.exhausted()) == {"gemini"}
    second = await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
    assert second.served_model == "groq/fallback" and second.fallback
    # the next call starts at the first live model and offers no exhausted fallback
    assert router.calls[1]["model"] == "text|groq/fallback"
    assert router.calls[1]["fallbacks"] == []
    exhausted = [p for t, _, p in events.items if t == "provider.exhausted"]
    assert len(exhausted) == 1  # once per provider per scan
    assert exhausted[0]["provider"] == "gemini"
    assert exhausted[0]["remaining"] == {
        "text": ["groq/fallback"],
        "vision": ["openrouter/v/vision:free"],
    }
    assert exhausted[0]["code"] == "daily_quota" and "message" not in exhausted[0]
    assert "gemini" in llm.exhausted_providers()


async def test_every_model_in_the_chain_exhausted_stops() -> None:
    watcher = QuotaWatcher()
    router = FakeRouter(_daily("gemini"), _daily("groq"))
    llm = _llm(router, watcher)
    with pytest.raises(LLMUnavailableError):
        await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
    with pytest.raises(QuotaExhaustedError) as info:
        await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
    assert info.value.family == "text"
    assert set(info.value.exhausted) == {"gemini", "groq"}
    assert "free-models-per-day" in info.value.exhausted["groq"]
    # no further request is sent once the chain is exhausted
    with pytest.raises(QuotaExhaustedError):
        await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
    assert len(router.calls) == 2


async def test_vision_chain_exhausted_stops_even_if_text_is_live() -> None:
    watcher = QuotaWatcher()
    watcher.record("gemini/primary", "requests per day (RPD)")
    watcher.record("openrouter/v/vision:free", "free-models-per-day")
    router = FakeRouter()
    llm = _llm(router, watcher)
    with pytest.raises(QuotaExhaustedError) as info:
        await llm.complete(agent="eyes", messages=MSGS, response_model=Verdict, family="vision")
    assert info.value.family == "vision" and router.calls == []


async def test_pre_call_check_refuses_exhausted_provider() -> None:
    from litellm.exceptions import RateLimitError

    watcher = QuotaWatcher()
    watcher.record("gemini/a", "Quota exceeded: GenerateRequestsPerDayPerProjectPerModel")
    with pytest.raises(RateLimitError, match="request not sent"):
        await watcher.async_pre_call_check({"litellm_params": {"model": "gemini/b"}})
    assert await watcher.async_pre_call_check({"litellm_params": {"model": "groq/x"}}) is None


async def test_real_router_falls_back_and_does_not_retry_the_exhausted_provider() -> None:
    """A real Router with retries: the primary's daily-quota failure is hidden by the
    fallback; the watcher records it, blocks LiteLLM's retries before they are sent, and later
    calls go straight to the fallback."""
    import litellm
    from litellm.integrations.custom_logger import CustomLogger

    daily = "Quota exceeded: GenerateRequestsPerDayPerProjectPerModel"

    class SentFailures(CustomLogger):
        def __init__(self) -> None:
            super().__init__()  # pyright: ignore[reportUnknownMemberType]
            self.sent: list[str] = []

        async def async_log_failure_event(
            self, kwargs: dict[str, Any], response_obj: Any, start_time: Any, end_time: Any
        ) -> None:
            if daily in str(kwargs.get("exception")):  # a request that reached the provider
                self.sent.append(str(kwargs.get("model")))

    counter = SentFailures()
    callbacks: list[Any] = litellm.callbacks  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    callbacks.append(counter)
    try:
        watcher = install_watcher()
        settings = _settings(
            llm_primary_model="gemini/quota-primary", llm_num_retries=2, llm_rate_limit_retries=2
        )
        router = build_router(
            settings,
            extra_params={
                "gemini/quota-primary": {"mock_response": Exception(daily)},
                "groq/fallback": {"mock_response": GOOD},
            },
        )
        events = Events()
        llm = RoutedLLM(
            router=cast(CompletionRouter, router),
            settings=settings,
            ledger=TokenLedger(max_tokens=None, max_seconds=None),
            scan_id="s",
            emit=events,
        )
        first = await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
        assert first.fallback  # served by groq
        assert "gemini" in watcher.exhausted()
        second = await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
        assert second.served_model.startswith("groq/")
        assert len(counter.sent) == 1  # one real request to gemini, retries refused
        assert events.types().count("provider.exhausted") == 1
    finally:
        callbacks.remove(counter)


async def test_unrelated_exhausted_provider_does_not_stop() -> None:
    watcher = QuotaWatcher()
    watcher.record("openai/other", "requests per day (RPD)")
    events = Events()
    llm = _llm(FakeRouter(model_response(GOOD)), watcher, events)
    assert (await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)).value
    assert "provider.exhausted" not in events.types()


@pytest.mark.parametrize(
    ("now", "zone", "reset"),
    [
        ("2026-12-01T07:59:00+00:00", "America/Los_Angeles", "2026-12-01T08:00:00+00:00"),
        ("2026-12-01T08:00:00+00:00", "America/Los_Angeles", "2026-12-02T08:00:00+00:00"),
        ("2026-07-01T12:00:00+00:00", "America/Los_Angeles", "2026-07-02T07:00:00+00:00"),
        ("2026-12-01T23:00:00+00:00", "UTC", "2026-12-02T00:00:00+00:00"),
    ],
)
def test_next_reset(now: str, zone: str, reset: str) -> None:
    assert next_reset(datetime.fromisoformat(now), zone) == datetime.fromisoformat(reset)


def test_exhaustion_lasts_until_the_providers_reset() -> None:
    clock = [datetime(2026, 12, 1, 20, 0, tzinfo=UTC)]  # 12:00 Pacific
    watcher = QuotaWatcher(now=lambda: clock[0])
    watcher.record("gemini/m", "requests per day (RPD)")
    watcher.record("openrouter/x:free", "free-models-per-day")
    got = watcher.exhausted()
    assert got["gemini"].until == datetime(2026, 12, 2, 8, 0, tzinfo=UTC)  # midnight Pacific
    assert got["openrouter"].until == datetime(2026, 12, 2, 0, 0, tzinfo=UTC)  # 00:00 UTC
    clock[0] = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)
    assert set(watcher.exhausted()) == {"gemini"}  # OpenRouter has reset
    clock[0] = datetime(2026, 12, 2, 8, 0, tzinfo=UTC)
    assert watcher.exhausted() == {} and not watcher.is_exhausted("gemini/m")


def test_reset_zone_settings() -> None:
    s = _settings(llm_quota_reset_zones="gemini=America/Los_Angeles, groq=UTC")
    assert s.quota_reset_zones == {"gemini": "America/Los_Angeles", "groq": "UTC"}
    with pytest.raises(ValueError):
        _settings(llm_quota_reset_zones="gemini=Mars/Olympus")


async def test_smoke_check_reports_each_model() -> None:
    calls: list[dict[str, Any]] = []

    async def fake(**kw: Any) -> Any:
        calls.append(kw)
        if kw["model"] == "groq/fallback":
            raise RuntimeError("Rate limit reached on requests per day (RPD)")
        if kw["model"] == "openrouter/v/vision:free":
            raise RuntimeError("model not found")
        return model_response("OK", model=kw["model"], tokens=(9, 1))

    checks = await check_models(_settings(), acompletion=fake)
    got = {(c.family, c.model): c for c in checks}
    assert set(got) == {
        ("text", "gemini/primary"),
        ("text", "groq/fallback"),
        ("vision", "gemini/primary"),
        ("vision", "openrouter/v/vision:free"),
    }
    assert (
        got[("text", "gemini/primary")].ok
        and got[("text", "gemini/primary")].completion_tokens == 1
    )
    assert got[("text", "groq/fallback")].daily_quota and not got[("text", "groq/fallback")].ok
    assert not got[("vision", "openrouter/v/vision:free")].daily_quota
    assert all(c["max_tokens"] == 1 and c["num_retries"] == 0 for c in calls)
    vision_call = next(c for c in calls if isinstance(c["messages"][0]["content"], list))
    assert vision_call["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/png")
    text = render_checks(checks)
    assert "QUOTA" in text and "FAIL" in text and "OK" in text


async def test_smoke_check_only_filter() -> None:
    async def fake(**kw: Any) -> Any:
        return model_response("OK", model=kw["model"])

    checks = await check_models(_settings(), acompletion=fake, only="gemini")
    assert {(c.family, c.model) for c in checks} == {
        ("text", "gemini/primary"),
        ("vision", "gemini/primary"),
    }


async def test_next_model_call_skips_a_provider_out_of_daily_quota() -> None:
    watcher = QuotaWatcher()
    watcher.record("groq/fallback", "requests per day (RPD)")
    router = FakeRouter()
    llm = _llm(router, watcher, Events())
    # the only model besides the primary is out of quota: nothing is sent
    assert not llm.has_live_fallback()
    with pytest.raises(LLMUnavailableError):
        await llm.complete(agent="judge", messages=MSGS, response_model=Verdict, skip_primary=True)
    assert router.calls == []
