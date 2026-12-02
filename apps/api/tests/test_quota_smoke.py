"""Daily-quota detection and the 1-token model smoke check (no network)."""

from __future__ import annotations

from typing import Any, cast

import pytest

from curbcut.core.config import Settings
from curbcut.llm.client import CompletionRouter, RoutedLLM
from curbcut.llm.errors import LLMUnavailableError, QuotaExhaustedError
from curbcut.llm.ledger import TokenLedger
from curbcut.llm.quota import QuotaWatcher, install_watcher, is_daily_quota_error
from curbcut.llm.router import build_router
from curbcut.llm.smoke import check_models, render_checks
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


async def test_daily_quota_on_final_error_stops() -> None:
    import httpx
    import openai

    request = httpx.Request("POST", "https://llm.invalid/")
    err = openai.RateLimitError(
        "free-models-per-day exceeded",
        response=httpx.Response(429, request=request),
        body=None,
    )
    watcher = QuotaWatcher()
    llm = _llm(FakeRouter(err, model_response(GOOD)), watcher)
    with pytest.raises(QuotaExhaustedError) as info:
        await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
    assert isinstance(info.value, LLMUnavailableError)
    assert "gemini/primary" in info.value.exhausted
    # no further request is sent once a configured model is out of daily quota
    with pytest.raises(QuotaExhaustedError):
        await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)


async def test_watcher_sees_primary_failure_hidden_by_fallback() -> None:
    """A real Router: the primary's daily-quota failure is masked by a successful fallback,
    but the process-wide watcher (LiteLLM keeps one callback per class) records it, and the
    *next* call stops."""
    watcher = install_watcher()
    settings = _settings(llm_primary_model="gemini/quota-primary")
    daily = "Quota exceeded: GenerateRequestsPerDayPerProjectPerModel"
    router = build_router(
        settings,
        extra_params={
            "gemini/quota-primary": {"mock_response": Exception(daily)},
            "groq/fallback": {"mock_response": GOOD},
        },
    )
    llm = RoutedLLM(
        router=cast(CompletionRouter, router),
        settings=settings,
        ledger=TokenLedger(max_tokens=None, max_seconds=None),
        scan_id="s",
        emit=Events(),
    )
    first = await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)
    assert first.fallback  # served by groq
    assert "gemini/quota-primary" in watcher.exhausted()
    with pytest.raises(QuotaExhaustedError):
        await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)


async def test_unrelated_exhausted_model_does_not_stop(tmp_path: Any) -> None:
    watcher = QuotaWatcher()
    watcher.record("openai/other", "requests per day (RPD)")
    llm = _llm(FakeRouter(model_response(GOOD)), watcher)
    assert (await llm.complete(agent="judge", messages=MSGS, response_model=Verdict)).value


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
