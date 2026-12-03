"""Test doubles for the LLM layer (no network)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from litellm import ModelResponse

from janus.core.events import ScanEvent, check_event


def model_response(
    content: str, model: str = "gemini/primary", tokens: tuple[int, int] = (10, 5)
) -> Any:
    resp = ModelResponse(
        model=model.partition("/")[2],
        choices=[{"message": {"role": "assistant", "content": content}}],
        usage={
            "prompt_tokens": tokens[0],
            "completion_tokens": tokens[1],
            "total_tokens": sum(tokens),
        },
    )
    hidden = {"litellm_model_name": model, "custom_llm_provider": model.partition("/")[0]}
    setattr(resp, "_hidden_params", hidden)  # noqa: B010 - LiteLLM sets this attribute the same way
    return resp


class FakeRouter:
    """Returns scripted replies in order; records every request."""

    def __init__(self, *replies: Any) -> None:
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    async def acompletion(self, *, model: str, messages: list[dict[str, Any]], **kw: Any) -> Any:
        self.calls.append({"model": model, "messages": messages, **kw})
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class Events:
    def __init__(self) -> None:
        self.items: list[tuple[str, str, dict[str, Any]]] = []

    async def __call__(
        self, scan_id: str, type: str, agent: str, payload: dict[str, Any] | None = None
    ) -> ScanEvent:
        check_event(type, payload or {})  # strict in tests (conftest): schema + registered type
        self.items.append((type, agent, payload or {}))
        return ScanEvent(
            scan_id=scan_id, ts=datetime.now(UTC), type=type, agent=agent, payload=payload or {}
        )

    def types(self) -> list[str]:
        return [t for t, _, _ in self.items]
