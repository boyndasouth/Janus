"""Errors raised by the LLM layer. The flow turns each into a deterministic-only fallback."""

from __future__ import annotations

from typing import Literal


class LLMError(Exception):
    """Base class for LLM-layer failures."""


class LLMUnavailableError(LLMError):
    """Every configured provider failed (after LiteLLM's retries and fallbacks)."""

    def __init__(self, agent: str, reason: str) -> None:
        super().__init__(f"{agent}: all LLM providers failed ({reason})")
        self.agent = agent
        self.reason = reason


class QuotaExhaustedError(LLMUnavailableError):
    """Every model in a chain (text or vision) is out of daily quota: stop using LLMs for this
    scan. One exhausted provider alone is not an error; calls continue on the others."""

    def __init__(self, agent: str, family: str, exhausted: dict[str, str]) -> None:
        providers = ", ".join(sorted(exhausted))
        super().__init__(
            agent, f"daily quota exhausted for every {family} model (providers: {providers})"
        )
        self.family = family
        self.exhausted = dict(exhausted)
        """provider -> 'until <reset> (<model>): <provider message>'"""


class BudgetExceededError(LLMError):
    """The scan hit MAX_TOKENS_PER_SCAN, MAX_SCAN_SECONDS or MAX_LLM_REQUESTS_PER_SCAN before
    this call."""

    def __init__(
        self, kind: Literal["tokens", "time", "requests"], used: float, limit: float
    ) -> None:
        super().__init__(f"scan {kind} budget exceeded ({used:g} of {limit:g})")
        self.kind = kind
        self.used = used
        self.limit = limit


class OutputValidationError(LLMError):
    """The model's output failed Pydantic validation twice (first try + one retry)."""

    def __init__(self, agent: str, error: str) -> None:
        super().__init__(f"{agent}: output failed validation after retry: {error}")
        self.agent = agent
        self.error = error


class CassetteMissError(LLMError):
    """Replay mode found no recorded response for this request."""

    def __init__(self, agent: str, key: str, path: str) -> None:
        super().__init__(
            f"{agent}: no cassette for request {key[:16]} (expected {path}). "
            "Re-record with LLM_CASSETTE_MODE=record_missing."
        )
        self.agent = agent
        self.key = key
