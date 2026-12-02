"""LiteLLM Router built from env settings: primary model + ordered fallbacks, text and vision.

Each configured model becomes a router group named "<family>|<model>", where family is "text" or
"vision". Text and vision have separate fallback chains, because a text-only fallback must never
receive images. LiteLLM retries each group (per-error-type `RetryPolicy`, exponential backoff),
cools down failing deployments, then moves to the next group in order.
"""

from __future__ import annotations

from typing import Any, Literal

import litellm
from litellm.router import Router
from litellm.types.router import RetryPolicy

from curbcut.core.config import Settings

Family = Literal["text", "vision"]


class LLMConfigError(ValueError):
    """LLM settings are missing or inconsistent."""


def group_name(family: Family, model: str) -> str:
    return f"{family}|{model}"


def provider_of(model: str) -> str:
    return model.partition("/")[0] if "/" in model else "openai"


def _dedupe(models: list[str]) -> list[str]:
    seen: set[str] = set()
    return [m for m in models if m and not (m in seen or seen.add(m))]


def _supports_vision(model: str) -> bool:
    try:
        return bool(litellm.supports_vision(model=model))
    except Exception:  # unknown model in LiteLLM's catalog  # noqa: BLE001
        return False


def chains(settings: Settings) -> dict[Family, list[str]]:
    """Ordered model chain per family: [primary, *fallbacks]."""
    if not settings.llm_primary_model:
        raise LLMConfigError("LLM_PRIMARY_MODEL is not set")
    text = _dedupe([settings.llm_primary_model, *settings.llm_fallback_models])
    vision_primary = settings.llm_vision_model or settings.llm_primary_model
    vision_fallbacks = settings.llm_vision_fallback_models or [
        m for m in settings.llm_fallback_models if _supports_vision(m)
    ]
    vision = _dedupe([vision_primary, *vision_fallbacks])
    return {"text": text, "vision": vision}


def build_router(
    settings: Settings, *, extra_params: dict[str, dict[str, Any]] | None = None
) -> Router:
    """Router for all configured models.

    `extra_params` adds LiteLLM params per model string (tests use `mock_response`).
    """
    extra = extra_params or {}
    model_list: list[dict[str, Any]] = []
    fallbacks: list[dict[str, list[str]]] = []
    for family, models in chains(settings).items():
        for model in models:
            params: dict[str, Any] = {
                "model": model,
                "timeout": settings.llm_timeout_s,
                "max_tokens": settings.llm_max_output_tokens,
                **extra.get(model, {}),
            }
            model_list.append({"model_name": group_name(family, model), "litellm_params": params})
        if len(models) > 1:
            fallbacks.append(
                {group_name(family, models[0]): [group_name(family, m) for m in models[1:]]}
            )
    retries = settings.llm_num_retries
    return Router(
        model_list=model_list,
        fallbacks=fallbacks,
        num_retries=retries,
        retry_policy=RetryPolicy(
            RateLimitErrorRetries=settings.llm_rate_limit_retries,
            TimeoutErrorRetries=retries,
            InternalServerErrorRetries=retries,
            ServiceUnavailableErrorRetries=retries,
            DefaultRetries=retries,
            # Retrying these never helps: go straight to the next provider.
            AuthenticationErrorRetries=0,
            BadRequestErrorRetries=0,
            NotFoundErrorRetries=0,
            ContentPolicyViolationErrorRetries=0,
        ),
        allowed_fails=settings.llm_allowed_fails,
        cooldown_time=settings.llm_cooldown_s,
    )
