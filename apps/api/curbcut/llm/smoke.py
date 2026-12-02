"""1-token smoke check of every configured model, text and vision, called directly (no Router,
no retries, no fallbacks) so each model's own status is visible."""

from __future__ import annotations

import base64
import io
import time
from collections.abc import Awaitable, Callable
from typing import Any

import litellm
from PIL import Image
from pydantic import BaseModel

from curbcut.core.config import Settings
from curbcut.llm.quota import is_daily_quota_error
from curbcut.llm.redact import clean_error
from curbcut.llm.router import Family, chains, provider_of

Completion = Callable[..., Awaitable[Any]]


class ModelCheck(BaseModel):
    family: Family
    model: str
    ok: bool
    in_catalog: bool
    """Known to the pinned LiteLLM's model map (affects only vision detection and cost)."""
    served: str | None = None
    seconds: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    daily_quota: bool = False
    error: str | None = None


def _probe_png() -> str:
    img = Image.new("RGB", (64, 64), (200, 30, 30))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _messages(family: Family) -> list[dict[str, Any]]:
    if family == "text":
        return [{"role": "user", "content": "Reply with the single word OK."}]
    return [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "What colour is this square? One word."},
                {"type": "image_url", "image_url": {"url": _probe_png()}},
            ],
        }
    ]


def in_catalog(model: str) -> bool:
    try:
        litellm.get_model_info(model=model)
    except Exception:  # unknown to the pinned catalog  # noqa: BLE001
        return False
    return True


async def check_models(
    settings: Settings,
    *,
    acompletion: Completion = litellm.acompletion,
    only: str | None = None,
) -> list[ModelCheck]:
    """Check each configured (family, model); `only` keeps models containing that text."""
    results: list[ModelCheck] = []
    for family, models in chains(settings).items():
        for model in models:
            if only and only not in model:
                continue
            started = time.monotonic()
            check = ModelCheck(family=family, model=model, ok=False, in_catalog=in_catalog(model))
            try:
                response = await acompletion(
                    model=model,
                    messages=_messages(family),
                    max_tokens=1,
                    timeout=settings.llm_timeout_s,
                    num_retries=0,
                    drop_params=True,
                )
            except Exception as exc:  # report every provider error, never raise  # noqa: BLE001
                check.error = clean_error(exc, settings.llm_error_max_chars)
                check.daily_quota = is_daily_quota_error(exc)
            else:
                hidden: dict[str, Any] = getattr(response, "_hidden_params", None) or {}
                usage = getattr(response, "usage", None)
                check.ok = True
                check.served = str(
                    hidden.get("litellm_model_name") or getattr(response, "model", "") or model
                )
                check.prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
                check.completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
            check.seconds = round(time.monotonic() - started, 2)
            results.append(check)
    return results


def render_checks(checks: list[ModelCheck]) -> str:
    lines = ["LLM smoke check (1-token request per model, no retries, no fallbacks):"]
    for c in checks:
        status = "OK  " if c.ok else ("QUOTA" if c.daily_quota else "FAIL")
        catalog = "" if c.in_catalog else "  [not in LiteLLM catalog]"
        detail = (
            f"served {c.served}, {c.prompt_tokens}+{c.completion_tokens} tok"
            if c.ok
            else c.error or ""
        )
        lines.append(
            f"  {status} {c.family:<6} {c.model:<48} {c.seconds:>5.1f}s  {detail}{catalog}"
        )
    providers = sorted({provider_of(c.model) for c in checks})
    lines.append(f"Providers: {', '.join(providers)}")
    return "\n".join(lines)
