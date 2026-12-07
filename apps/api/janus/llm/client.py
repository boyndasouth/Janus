"""RoutedLLM: the single path from an agent to a model.

Every call:
1. checks the scan budget (tokens and wall-clock)
2. answers from a cassette when one is recorded (mode permitting)
3. otherwise calls the LiteLLM Router (retries + ordered fallbacks) under a concurrency cap
4. records usage in the scan's TokenLedger and emits `llm.fallback` when a fallback served it
5. parses the reply into the agent's Pydantic model; on failure, retries once with the
   validation error in the prompt, then raises OutputValidationError (SPEC §14 rule 3)

Runs on the Flow's event loop (async only); see docs/DECISIONS.md for why this replaces a CrewAI
BaseLLM subclass.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol, cast

import litellm
import openai
from litellm.types.router import RouterRateLimitError
from pydantic import BaseModel, ValidationError

from janus.core import tracing
from janus.core.config import Settings
from janus.core.events import ScanEvent, emit_event
from janus.core.failures import DAILY_QUOTA, INVALID_OUTPUT, LLM_UNAVAILABLE, describe_llm_error
from janus.llm.cassette import Cassette
from janus.llm.errors import (
    CassetteMissError,
    LLMError,
    LLMUnavailableError,
    OutputValidationError,
    QuotaExhaustedError,
)
from janus.llm.ledger import TokenLedger
from janus.llm.quota import QuotaWatcher, install_watcher, is_daily_quota_error
from janus.llm.redact import clean_error
from janus.llm.router import Family, chains, group_name, provider_of

log = logging.getLogger(__name__)

EmitFn = Callable[[str, str, str, dict[str, Any] | None], Awaitable[ScanEvent]]
Messages = list[dict[str, Any]]

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.I)
_PROVIDER_ERRORS: tuple[type[Exception], ...] = (openai.APIError, RouterRateLimitError)

RETRY_PROMPT = (
    "Your previous reply did not match the required JSON schema.\n"
    "Validation error:\n{error}\n\n"
    "Reply again with only the corrected JSON object. Do not add commentary."
)


def json_instructions(response_model: type[BaseModel]) -> str:
    """System-prompt text asking for JSON that matches the agent's output model."""
    schema = json.dumps(response_model.model_json_schema(), separators=(",", ":"))
    return (
        "Reply with a single JSON object and nothing else (no Markdown, no commentary). "
        f"It must validate against this JSON Schema:\n{schema}"
    )


def _decode(text: str) -> tuple[Any, int]:
    """`json.loads`, with one tolerance: when the text is a complete, valid JSON object followed
    by stray characters ("Extra data", e.g. a duplicated `],"cannot_fix":[]}`), return that
    object and the length of the ignored tail. Nothing is repaired: every other JSON error
    (missing or unbalanced brackets, bad values, an array or scalar first) still raises."""
    try:
        return json.loads(text), 0
    except json.JSONDecodeError as exc:
        if exc.msg != "Extra data":
            raise
        value, end = json.JSONDecoder().raw_decode(text)
        if not isinstance(value, dict):
            raise
        obj: dict[str, Any] = cast(dict[str, Any], value)
        return obj, len(text) - end


def parse_output_with_tail[T: BaseModel](
    content: str, response_model: type[T], context: dict[str, Any] | None = None
) -> tuple[T, int]:
    """Parse model text into `response_model`: (value, characters of stray tail ignored).
    Raises ValueError / ValidationError. The value goes through the full schema validation."""
    text = _FENCE_RE.sub("", content.strip()).strip()
    if not text.startswith(("{", "[")):
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("no JSON object found in the reply")
        text = text[start : end + 1]
    data, tail = _decode(text)
    return response_model.model_validate(data, context=context), tail


def parse_output[T: BaseModel](
    content: str, response_model: type[T], context: dict[str, Any] | None = None
) -> T:
    """Parse model text into `response_model`. Raises ValueError / ValidationError."""
    return parse_output_with_tail(content, response_model, context)[0]


def _error_fields(exc: Exception) -> list[str]:
    """Schema field paths that failed validation (names from our models, never model text)."""
    if not isinstance(exc, ValidationError):
        return []
    return [".".join(str(p) for p in err["loc"]) or "(root)" for err in exc.errors()[:20]]


def _invalid_output(attempt: int, exc: Exception) -> dict[str, Any]:
    return {"attempt": attempt, **INVALID_OUTPUT.payload(), "fields": _error_fields(exc)}


def _short_error(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        lines = [
            f"- {'.'.join(str(p) for p in err['loc']) or '(root)'}: {err['msg']}"
            for err in exc.errors()[:20]
        ]
        return "\n".join(lines)
    return f"- {exc}"[:1000]


class CompletionRouter(Protocol):
    async def acompletion(self, *, model: str, messages: Messages, **kwargs: Any) -> Any: ...


@dataclass(frozen=True)
class LLMResult[T: BaseModel]:
    value: T
    served_model: str
    provider: str
    attempts: int
    """1, or 2 when the first reply failed validation."""
    fallback: bool
    replayed: bool


@dataclass(frozen=True)
class _Reply:
    content: str
    served_model: str
    provider: str
    fallback: bool
    replayed: bool
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0


class RoutedLLM:
    """One per scan. Safe to call concurrently from many agents on the same event loop."""

    def __init__(
        self,
        *,
        router: CompletionRouter,
        settings: Settings,
        ledger: TokenLedger,
        scan_id: str,
        cassette: Cassette | None = None,
        emit: EmitFn = emit_event,
        watcher: QuotaWatcher | None = None,
    ) -> None:
        self._router = router
        self._watcher = watcher or install_watcher(
            max_chars=settings.llm_error_max_chars,
            reset_zones=settings.quota_reset_zones,
            default_zone=settings.llm_quota_reset_default_zone,
        )
        self._error_chars = settings.llm_error_max_chars
        self._chains = chains(settings)
        self._providers = {provider_of(m) for chain in self._chains.values() for m in chain}
        self._announced: set[str] = set()
        self._ledger = ledger
        self._scan_id = scan_id
        self._cassette = cassette
        self._emit = emit
        self._semaphore = asyncio.Semaphore(max(1, settings.llm_max_concurrency))

    @property
    def ledger(self) -> TokenLedger:
        return self._ledger

    async def complete[T: BaseModel](
        self,
        *,
        agent: str,
        messages: Messages,
        response_model: type[T],
        family: Family = "text",
        context: dict[str, Any] | None = None,
        max_attempts: int = 2,
        skip_primary: bool = False,
    ) -> LLMResult[T]:
        """`max_attempts` 1 turns off the validation retry (the caller is already a retry).
        `skip_primary` sends the request to the next live model of the family's chain instead
        of the primary (NoFallbackModelError when there is none); it is budgeted like any call."""
        conversation = list(messages)
        last = max(1, min(2, max_attempts))
        for attempt in range(1, last + 1):
            reply = await self._call(agent, family, conversation, response_model, skip_primary)
            try:
                value, tail = parse_output_with_tail(reply.content, response_model, context)
            except (ValidationError, ValueError) as exc:
                error = _short_error(exc)
                log.info("%s: invalid output (attempt %d): %s", agent, attempt, error)
                if attempt == last:
                    await self._emit(
                        self._scan_id, "llm.invalid_output", agent, _invalid_output(attempt, exc)
                    )
                    raise OutputValidationError(agent, error) from None
                await self._emit(
                    self._scan_id, "llm.invalid_output", agent, _invalid_output(1, exc)
                )
                conversation = [
                    *conversation,
                    {"role": "assistant", "content": reply.content},
                    {"role": "user", "content": RETRY_PROMPT.format(error=error)},
                ]
                continue
            if tail:
                log.info(
                    "%s: ignored %d stray characters after a complete JSON object", agent, tail
                )
                with tracing.span(
                    "llm.json_tail_ignored",
                    {"janus.agent": agent, "janus.llm.json_tail_chars": tail},
                ):
                    pass
                await self._emit(
                    self._scan_id,
                    "llm.json_tail_ignored",
                    agent,
                    {"attempt": attempt, "chars": tail},
                )
            return LLMResult(
                value=value,
                served_model=reply.served_model,
                provider=reply.provider,
                attempts=attempt,
                fallback=reply.fallback,
                replayed=reply.replayed,
            )
        raise AssertionError("unreachable")  # pragma: no cover

    def exhausted_providers(self) -> dict[str, str]:
        """Configured providers out of daily quota: provider -> 'until <reset> ...: message'."""
        return {
            p: e.describe() for p, e in self._watcher.exhausted().items() if p in self._providers
        }

    def _live(self, family: Family) -> list[str]:
        exhausted = self._watcher.exhausted()
        return [m for m in self._chains[family] if provider_of(m) not in exhausted]

    def _raise_if_chain_exhausted(self, agent: str, family: Family) -> list[str]:
        """The family's live models, in order; QuotaExhaustedError when none is left."""
        live = self._live(family)
        if not live:
            chain = {provider_of(m) for m in self._chains[family]}
            raise QuotaExhaustedError(
                agent,
                family,
                {p: why for p, why in self.exhausted_providers().items() if p in chain},
            )
        return live

    async def _announce_exhausted(self, agent: str) -> None:
        """Emit provider.exhausted once per scan for each newly exhausted configured provider."""
        for provider, entry in self._watcher.exhausted().items():
            if provider not in self._providers or provider in self._announced:
                continue
            self._announced.add(provider)
            await self._emit(
                self._scan_id,
                "provider.exhausted",
                agent,
                {
                    "provider": provider,
                    "model": entry.model,
                    "until": entry.until.isoformat(),
                    "code": DAILY_QUOTA,
                    "remaining": {f: self._live(f) for f in self._chains},
                },
            )

    async def _call(
        self,
        agent: str,
        family: Family,
        messages: Messages,
        response_model: type[BaseModel],
        skip_primary: bool = False,
    ) -> _Reply:
        """One request (or replay), traced as a Langfuse generation: model, tokens, cost."""
        with tracing.span(
            f"llm.{agent}",
            {
                "langfuse.observation.type": "generation",
                "janus.agent": agent,
                "janus.llm.family": family,
                "gen_ai.request.model": self._chains[family][0],
            },
        ) as span:
            try:
                reply = await self._request(agent, family, messages, response_model, skip_primary)
            except LLMError as exc:
                tracing.fail(span, describe_llm_error(exc).code)
                raise
            usage = {"input": reply.prompt_tokens, "output": reply.completion_tokens}
            tracing.set_attributes(
                span,
                {
                    "gen_ai.response.model": reply.served_model,
                    "janus.llm.provider": reply.provider,
                    "gen_ai.usage.input_tokens": reply.prompt_tokens,
                    "gen_ai.usage.output_tokens": reply.completion_tokens,
                    "langfuse.observation.usage_details": usage,
                    "langfuse.observation.cost_details": {"total": round(reply.cost_usd, 8)},
                    "janus.llm.replayed": reply.replayed,
                    "janus.llm.fallback": reply.fallback,
                },
            )
            return reply

    def has_live_fallback(self, family: Family = "text") -> bool:
        """True when a model other than the primary is configured and not out of quota."""
        return any(m != self._chains[family][0] for m in self._live(family))

    async def _request(
        self,
        agent: str,
        family: Family,
        messages: Messages,
        response_model: type[BaseModel],
        skip_primary: bool = False,
    ) -> _Reply:
        self._ledger.check()
        cassette = self._cassette
        key = ""
        if cassette is not None and cassette.mode != "off":
            key = cassette.key(
                agent=agent, family=family, messages=messages, response_model=response_model
            )
            recording = cassette.load(agent, key) if cassette.reads else None
            if recording is not None:
                self._ledger.record(
                    agent=agent,
                    provider=recording.provider,
                    model=recording.served_model,
                    prompt_tokens=recording.prompt_tokens,
                    completion_tokens=recording.completion_tokens,
                    replayed=True,
                )
                return _Reply(
                    content=recording.content,
                    served_model=recording.served_model,
                    provider=recording.provider,
                    fallback=recording.served_model != self._chains[family][0],
                    replayed=True,
                    prompt_tokens=recording.prompt_tokens,
                    completion_tokens=recording.completion_tokens,
                )
            if cassette.mode == "replay":
                raise CassetteMissError(agent, key, str(cassette.path(agent, key)))

        await self._announce_exhausted(agent)
        self._raise_if_chain_exhausted(agent, family)
        primary = self._chains[family][0]
        failure: str | None = None
        response: Any = None
        async with self._semaphore:
            # checked again inside the semaphore: a call that just finished may have used up
            # a provider's quota while this one waited
            live = self._raise_if_chain_exhausted(agent, family)
            if skip_primary:
                live = [m for m in live if m != primary]
                if not live:  # nothing is sent, so nothing is counted
                    raise LLMUnavailableError(agent, "no live model besides the primary")
            routing: dict[str, Any] = {}
            if live != self._chains[family]:
                # skip exhausted providers; the watcher's pre-call check also refuses them
                rest = [group_name(family, m) for m in live[1:]]
                routing["fallbacks"] = [{group_name(family, live[0]): rest}] if rest else []
            try:
                response = await self._router.acompletion(
                    model=group_name(family, live[0]),
                    messages=messages,
                    response_format={"type": "json_object"},
                    drop_params=True,
                    metadata={"scan_id": self._scan_id, "agent": agent},
                    **routing,
                )
            except _PROVIDER_ERRORS as exc:
                failure = clean_error(exc, self._error_chars)
                if is_daily_quota_error(exc):
                    # the Router's callbacks record what they see; this covers routers that
                    # don't run LiteLLM callbacks
                    self._watcher.record(_failed_model(exc, live), exc)
        await self._announce_exhausted(agent)
        if failure is not None:
            self._ledger.record_failure(agent=agent)
            self._raise_if_chain_exhausted(agent, family)
            log.warning("%s: every %s provider failed: %s", agent, family, failure)
            await self._emit(
                self._scan_id,
                "llm.unavailable",
                agent,
                {"family": family} | LLM_UNAVAILABLE.payload(),
            )
            raise LLMUnavailableError(agent, failure)

        content, served, provider, prompt_tokens, completion_tokens = _unpack(response)
        fallback = served != primary
        cost = _cost(response)
        self._ledger.record(
            agent=agent,
            provider=provider,
            model=served,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost,
        )
        if fallback:
            await self._emit(
                self._scan_id,
                "llm.fallback",
                agent,
                {"family": family, "requested": primary, "served": served},
            )
        if cassette is not None and cassette.writes:
            cassette.save(
                agent=agent,
                key=key,
                family=family,
                served_model=served,
                provider=provider,
                content=content,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                messages=messages,
            )
        return _Reply(
            content=content,
            served_model=served,
            provider=provider,
            fallback=fallback,
            replayed=False,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost,
        )


def _failed_model(exc: BaseException, live: list[str]) -> str:
    """The live model whose provider raised `exc` (LiteLLM errors name it), else the first."""
    provider = getattr(exc, "llm_provider", None)
    return next((m for m in live if provider and provider_of(m) == provider), live[0])


def _unpack(response: Any) -> tuple[str, str, str, int, int]:
    hidden: dict[str, Any] = getattr(response, "_hidden_params", None) or {}
    served = str(hidden.get("litellm_model_name") or getattr(response, "model", "") or "unknown")
    provider = str(hidden.get("custom_llm_provider") or provider_of(served))
    if "/" not in served:
        served = f"{provider}/{served}"
    message = response.choices[0].message
    content = str(getattr(message, "content", None) or "")
    usage = getattr(response, "usage", None)
    prompt = int(getattr(usage, "prompt_tokens", 0) or 0)
    completion = int(getattr(usage, "completion_tokens", 0) or 0)
    return content, served, provider, prompt, completion


def _cost(response: Any) -> float:
    try:
        return float(litellm.completion_cost(completion_response=response) or 0.0)
    except Exception:  # unknown/free models have no price  # noqa: BLE001
        return 0.0
