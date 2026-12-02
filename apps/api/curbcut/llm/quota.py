"""Daily-quota tracking per provider.

A daily quota (RPD/TPD) won't recover within a scan, and failed requests can still count
against some providers' quotas (OpenRouter free models count them), so a provider that
reports one is marked exhausted until its next daily reset and is not called again before
then:
- `QuotaWatcher` is a LiteLLM callback. It sees every failed deployment attempt, including
  the primary's failure that a successful fallback hides from the caller, and records the
  daily-quota ones.
- Its `async_pre_call_check` runs before every request the Router sends (retries and
  fallbacks included) and refuses requests to an exhausted provider, so LiteLLM's own
  RateLimitError retries never reach that provider.
- RoutedLLM routes each call over the models that are still live and stops the scan only when
  a whole chain (text or vision) is exhausted.

Reset times are midnight in a per-provider time zone (LLM_QUOTA_RESET_ZONES; Gemini resets at
midnight Pacific, OpenRouter at 00:00 UTC; any other provider defaults to UTC). The record is
process-wide and in memory: the long-lived worker keeps it, and each CLI run starts clean.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import litellm
from litellm.exceptions import RateLimitError
from litellm.integrations.custom_logger import CustomLogger

from curbcut.llm.redact import clean_error
from curbcut.llm.router import provider_of

_DAILY = re.compile(
    r"per[ _-]?day|perday|\bRPD\b|\bTPD\b|daily (?:limit|quota|request)|free-models-per-day",
    re.IGNORECASE,
)
DEFAULT_RESET_ZONES = {"gemini": "America/Los_Angeles", "openrouter": "UTC"}


def is_daily_quota_error(error: BaseException | str) -> bool:
    text = error if isinstance(error, str) else f"{type(error).__name__}: {error}"
    return bool(_DAILY.search(text))


def next_reset(now: datetime, zone: str) -> datetime:
    """The next local midnight in `zone` after `now`, in UTC."""
    tz = ZoneInfo(zone)
    local = now.astimezone(tz)
    midnight = datetime.combine(local.date() + timedelta(days=1), time(0), tzinfo=tz)
    return midnight.astimezone(UTC)


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Exhaustion:
    provider: str
    model: str
    """The model whose request reported the daily quota."""
    until: datetime
    """UTC time of the provider's next daily reset."""
    message: str
    """Provider error text, redacted and capped."""

    def describe(self) -> str:
        return f"until {self.until:%Y-%m-%d %H:%M} UTC ({self.model}): {self.message}"


class QuotaWatcher(CustomLogger):
    """Providers whose requests failed with a daily-quota error, until their reset."""

    def __init__(self, now: Callable[[], datetime] = _utcnow) -> None:
        super().__init__()  # pyright: ignore[reportUnknownMemberType]
        self._lock = threading.Lock()
        self._exhausted: dict[str, Exhaustion] = {}
        self._now = now
        self.max_chars = 1_000
        """Cap on the stored provider message (LLM_ERROR_MAX_CHARS)."""
        self.reset_zones = dict(DEFAULT_RESET_ZONES)
        self.default_zone = "UTC"

    def record(self, model: str, error: BaseException | str) -> Exhaustion | None:
        """Mark the model's provider exhausted if `error` is a daily-quota error."""
        if not is_daily_quota_error(error):
            return None
        provider = provider_of(model)
        zone = self.reset_zones.get(provider, self.default_zone)
        entry = Exhaustion(
            provider=provider,
            model=model,
            until=next_reset(self._now(), zone),
            message=clean_error(error, self.max_chars),
        )
        with self._lock:
            current = self._exhausted.get(provider)
            if current is None or current.until <= self._now():
                self._exhausted[provider] = entry
                return entry
            return current

    def exhausted(self) -> dict[str, Exhaustion]:
        """provider -> exhaustion, for providers whose reset time has not passed."""
        now = self._now()
        with self._lock:
            for provider in [p for p, e in self._exhausted.items() if e.until <= now]:
                del self._exhausted[provider]
            return dict(self._exhausted)

    def is_exhausted(self, model: str) -> bool:
        return provider_of(model) in self.exhausted()

    def clear(self) -> None:
        with self._lock:
            self._exhausted.clear()

    # ---- LiteLLM callback hooks ---------------------------------------------------------

    def _from_kwargs(self, kwargs: dict[str, Any]) -> None:
        error = kwargs.get("exception")
        params: dict[str, Any] = kwargs.get("litellm_params") or {}
        model = str(kwargs.get("model") or params.get("model") or "unknown")
        provider = params.get("custom_llm_provider")
        if provider and "/" not in model:
            model = f"{provider}/{model}"
        if error is not None:
            self.record(model, error)

    async def async_log_failure_event(
        self, kwargs: dict[str, Any], response_obj: Any, start_time: Any, end_time: Any
    ) -> None:
        self._from_kwargs(kwargs)

    def log_failure_event(
        self, kwargs: dict[str, Any], response_obj: Any, start_time: Any, end_time: Any
    ) -> None:
        self._from_kwargs(kwargs)

    def _refuse_exhausted(self, deployment: dict[str, Any]) -> None:
        params: dict[str, Any] = deployment.get("litellm_params") or {}
        model = str(params.get("model") or "")
        hit = self.exhausted().get(provider_of(model)) if model else None
        if hit is not None:
            raise RateLimitError(
                message=(
                    f"CurbCut: {hit.provider} daily quota exhausted until "
                    f"{hit.until:%Y-%m-%d %H:%M} UTC; request not sent"
                ),
                llm_provider=hit.provider,
                model=model,
            )

    async def async_pre_call_check(
        self, deployment: dict[str, Any], parent_otel_span: Any = None
    ) -> dict[str, Any] | None:
        self._refuse_exhausted(deployment)
        return None

    def pre_call_check(self, deployment: dict[str, Any]) -> dict[str, Any] | None:
        self._refuse_exhausted(deployment)
        return None


WATCHER = QuotaWatcher()


def install_watcher(
    *,
    max_chars: int | None = None,
    reset_zones: dict[str, str] | None = None,
    default_zone: str | None = None,
) -> QuotaWatcher:
    """Register the process-wide watcher with LiteLLM (idempotent) and apply settings."""
    if max_chars is not None:
        WATCHER.max_chars = max_chars
    if reset_zones is not None:
        WATCHER.reset_zones = dict(reset_zones)
    if default_zone is not None:
        WATCHER.default_zone = default_zone
    callbacks: list[Any] = litellm.callbacks  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    if WATCHER not in callbacks:
        callbacks.append(WATCHER)
    return WATCHER
