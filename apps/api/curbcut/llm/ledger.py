"""Per-scan token, request and cost accounting, plus the budget guard."""

from __future__ import annotations

import time
from collections.abc import Callable

from pydantic import BaseModel, ConfigDict

from curbcut.llm.errors import BudgetExceededError


class Usage(BaseModel):
    requests: int = 0
    replayed: int = 0
    """Requests answered from a cassette (counted in tokens so budgets behave the same)."""
    failures: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0

    def add(self, *, prompt: int, completion: int, cost: float, replayed: bool) -> None:
        self.requests += 1
        self.replayed += int(replayed)
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        self.total_tokens += prompt + completion
        self.cost_usd += cost


class LedgerSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    total: Usage
    by_agent: dict[str, Usage]
    by_provider: dict[str, Usage]
    """Keyed by the provider that actually served the call (e.g. gemini, groq)."""
    by_model: dict[str, Usage]
    elapsed_s: float


class TokenLedger:
    """Accumulates usage for one scan. Single event loop: no locking needed."""

    def __init__(
        self,
        *,
        max_tokens: int | None,
        max_seconds: float | None,
        max_requests: int | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_tokens = max_tokens
        self._max_seconds = max_seconds
        self._max_requests = max_requests
        self._clock = clock
        self._started = clock()
        self._total = Usage()
        self._by_agent: dict[str, Usage] = {}
        self._by_provider: dict[str, Usage] = {}
        self._by_model: dict[str, Usage] = {}

    @property
    def total_tokens(self) -> int:
        return self._total.total_tokens

    @property
    def elapsed_s(self) -> float:
        return self._clock() - self._started

    @property
    def requests(self) -> int:
        """LLM calls made so far, failed ones included (validation retries are calls too;
        LiteLLM's internal HTTP retries are not visible here)."""
        return self._total.requests + self._total.failures

    def requests_left(self) -> int | None:
        return None if self._max_requests is None else max(0, self._max_requests - self.requests)

    def check(self) -> None:
        """Raise BudgetExceededError if the scan is over its token, time or request budget."""
        if self._max_tokens is not None and self._total.total_tokens >= self._max_tokens:
            raise BudgetExceededError("tokens", self._total.total_tokens, self._max_tokens)
        if self._max_seconds is not None and self.elapsed_s >= self._max_seconds:
            raise BudgetExceededError("time", round(self.elapsed_s, 1), self._max_seconds)
        if self._max_requests is not None and self.requests >= self._max_requests:
            raise BudgetExceededError("requests", self.requests, self._max_requests)

    def record(
        self,
        *,
        agent: str,
        provider: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float = 0.0,
        replayed: bool = False,
    ) -> None:
        for bucket in (
            self._total,
            self._by_agent.setdefault(agent, Usage()),
            self._by_provider.setdefault(provider, Usage()),
            self._by_model.setdefault(model, Usage()),
        ):
            bucket.add(
                prompt=prompt_tokens, completion=completion_tokens, cost=cost_usd, replayed=replayed
            )

    def record_failure(self, *, agent: str) -> None:
        self._total.failures += 1
        self._by_agent.setdefault(agent, Usage()).failures += 1

    def snapshot(self) -> LedgerSnapshot:
        def copy(d: dict[str, Usage]) -> dict[str, Usage]:
            return {k: v.model_copy() for k, v in sorted(d.items())}

        return LedgerSnapshot(
            total=self._total.model_copy(),
            by_agent=copy(self._by_agent),
            by_provider=copy(self._by_provider),
            by_model=copy(self._by_model),
            elapsed_s=round(self.elapsed_s, 2),
        )
