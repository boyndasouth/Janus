"""Daily-quota detection. A daily quota (RPD/TPD) won't recover within a scan, and failed
requests can still count against some providers' quotas (e.g. OpenRouter free models), so
the scan stops using LLMs at once instead of retrying.

LiteLLM's Router retries and falls back internally, so a primary's daily-quota failure is
often invisible to the caller when a fallback succeeds. `QuotaWatcher` is a LiteLLM callback
that sees every failed deployment attempt and records daily-quota failures.
"""

from __future__ import annotations

import re
import threading
from typing import Any

import litellm
from litellm.integrations.custom_logger import CustomLogger

from curbcut.llm.redact import clean_error

_DAILY = re.compile(
    r"per[ _-]?day|perday|\bRPD\b|\bTPD\b|daily (?:limit|quota|request)|free-models-per-day",
    re.IGNORECASE,
)


def is_daily_quota_error(error: BaseException | str) -> bool:
    text = error if isinstance(error, str) else f"{type(error).__name__}: {error}"
    return bool(_DAILY.search(text))


class QuotaWatcher(CustomLogger):
    """Records models whose requests failed with a daily-quota error (process-wide)."""

    def __init__(self) -> None:
        super().__init__()  # pyright: ignore[reportUnknownMemberType]
        self._lock = threading.Lock()
        self._exhausted: dict[str, str] = {}
        self.max_chars = 1_000
        """Cap on the stored provider message (set from LLM_ERROR_MAX_CHARS)."""

    def record(self, model: str, error: BaseException | str) -> None:
        if is_daily_quota_error(error):
            with self._lock:
                self._exhausted.setdefault(model, clean_error(error, self.max_chars))

    def exhausted(self) -> dict[str, str]:
        with self._lock:
            return dict(self._exhausted)

    def clear(self) -> None:
        with self._lock:
            self._exhausted.clear()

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


WATCHER = QuotaWatcher()


def install_watcher(*, max_chars: int | None = None) -> QuotaWatcher:
    """Register the process-wide watcher with LiteLLM (idempotent)."""
    if max_chars is not None:
        WATCHER.max_chars = max_chars
    callbacks: list[Any] = litellm.callbacks  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    if WATCHER not in callbacks:
        callbacks.append(WATCHER)
    return WATCHER
