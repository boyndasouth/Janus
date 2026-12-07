"""Langfuse traces over OpenTelemetry (OTLP/HTTP): one trace per scan, spans per flow step,
tool and LLM call, with token and cost attributes.

- Off unless LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY and LANGFUSE_HOST are all set; then every
  helper here is a no-op and nothing is sent.
- A private TracerProvider, never the global one: spans other libraries create (CrewAI,
  LiteLLM) could carry prompts or page content and never reach this exporter.
- Only allowlisted attribute keys with scalar values are recorded (`ALLOWED_ATTRIBUTES`);
  strings are clipped. Prompts, completions, page HTML, URLs, selectors, user ids and
  exception text are never attributes. Failures carry the public `code` only.
"""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.sampling import TraceIdRatioBased
from opentelemetry.trace import Span, Status, StatusCode

from janus.core.config import Settings

log = logging.getLogger(__name__)

ALLOWED_ATTRIBUTES: frozenset[str] = frozenset(
    {
        # Langfuse trace / observation fields (OTel attribute mapping)
        "langfuse.trace.name",
        "langfuse.session.id",
        "langfuse.trace.tags",
        "langfuse.observation.type",
        "langfuse.observation.level",
        "langfuse.observation.cost_details",
        "langfuse.observation.usage_details",
        # GenAI semantic conventions
        "gen_ai.system",
        "gen_ai.request.model",
        "gen_ai.response.model",
        "gen_ai.usage.input_tokens",
        "gen_ai.usage.output_tokens",
        # Janus
        "janus.scan.page_budget",
        "janus.scan.status",
        "janus.scan.ai",
        "janus.scan.pages",
        "janus.scan.clusters",
        "janus.scan.verified",
        "janus.scan.requests",
        "janus.scan.tokens",
        "janus.scan.cost_usd",
        "janus.step",
        "janus.agent",
        "janus.tool",
        "janus.tool.status",
        "janus.llm.family",
        "janus.llm.provider",
        "janus.llm.replayed",
        "janus.llm.fallback",
        "janus.llm.json_tail_chars",
        "janus.error.code",
    }
)
MAX_STRING = 80

_provider: TracerProvider | None = None
_tracer: trace.Tracer | None = None
_root: ContextVar[Span | None] = ContextVar("janus_trace_root", default=None)


def enabled(settings: Settings) -> bool:
    return bool(
        settings.langfuse_public_key and settings.langfuse_secret_key and settings.langfuse_host
    )


def _exporter(settings: Settings) -> SpanExporter:
    token = base64.b64encode(
        f"{settings.langfuse_public_key}:{settings.langfuse_secret_key}".encode()
    ).decode()
    return OTLPSpanExporter(
        endpoint=settings.langfuse_host.rstrip("/") + "/api/public/otel/v1/traces",
        headers={"Authorization": f"Basic {token}"},
        timeout=10,
    )


def configure(settings: Settings, exporter: SpanExporter | None = None) -> bool:
    """Set up the private provider once (idempotent). Tests pass an in-memory exporter.
    Returns whether tracing is on."""
    global _provider, _tracer
    if _provider is not None:
        return True
    if exporter is None:
        if not enabled(settings):
            return False
        exporter = _exporter(settings)
    _provider = TracerProvider(
        resource=Resource.create({"service.name": "janus"}),
        sampler=TraceIdRatioBased(settings.trace_sample_rate),
    )
    _provider.add_span_processor(BatchSpanProcessor(exporter))
    _tracer = _provider.get_tracer("janus")
    return True


def flush(timeout_ms: int = 5_000) -> None:
    if _provider is not None:
        _provider.force_flush(timeout_ms)


def shutdown() -> None:
    """Flush and drop the provider (tests, process exit)."""
    global _provider, _tracer
    if _provider is not None:
        _provider.shutdown()
    _provider = None
    _tracer = None


def clean(attributes: dict[str, Any]) -> dict[str, str | int | float | bool]:
    """Allowlisted keys with scalar values; strings clipped; dicts/lists as short JSON."""
    out: dict[str, str | int | float | bool] = {}
    for key, value in attributes.items():
        if key not in ALLOWED_ATTRIBUTES or value is None:
            continue
        if isinstance(value, bool | int | float):
            out[key] = value
        elif isinstance(value, str):
            out[key] = value[:MAX_STRING]
        elif isinstance(value, dict | list):
            text = json.dumps(value, separators=(",", ":"))
            if len(text) <= MAX_STRING:
                out[key] = text
    return out


def set_attributes(span: Span | None, attributes: dict[str, Any]) -> None:
    if span is not None and span.is_recording():
        span.set_attributes(clean(attributes))


def fail(span: Span | None, code: str) -> None:
    """Mark a span failed with a public failure code (never exception text)."""
    if span is not None and span.is_recording():
        span.set_attributes(
            clean({"janus.error.code": code, "langfuse.observation.level": "ERROR"})
        )
        span.set_status(Status(StatusCode.ERROR, code))


@contextmanager
def scan_trace(scan_id: str, attributes: dict[str, Any]) -> Generator[Span | None]:
    """The root span of one scan: a new trace, whatever span is current."""
    if _tracer is None:
        yield None
        return
    with _tracer.start_as_current_span(
        "scan",
        context=otel_context.Context(),
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        span.set_attributes(
            clean({"langfuse.trace.name": "scan", "langfuse.session.id": scan_id} | attributes)
        )
        token = _root.set(span)
        try:
            yield span
        finally:
            _root.reset(token)


@contextmanager
def span(name: str, attributes: dict[str, Any] | None = None) -> Generator[Span | None]:
    """A child span of the current one; a no-op outside a scan trace or when tracing is off."""
    if _tracer is None or _root.get() is None:
        yield None
        return
    with _tracer.start_as_current_span(
        name, record_exception=False, set_status_on_exception=False
    ) as current:
        current.set_attributes(clean(attributes or {}))
        yield current
