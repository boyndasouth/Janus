"""Langfuse tracing (janus/core/tracing.py): span tree, allowlisted attributes, no page content,
and nothing at all when the keys are missing. Spans go to an in-memory exporter."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from janus.core import tracing
from janus.core.config import Settings
from janus.flows.run import run_scan
from tests.expected import fixtures_dir
from tests.llm_fakes import Events
from tests.test_cassette_replay import NoNetworkRouter


@pytest.fixture
def exporter() -> Iterator[InMemorySpanExporter]:
    tracing.shutdown()
    memory = InMemorySpanExporter()
    assert tracing.configure(Settings(_env_file=None), exporter=memory)  # pyright: ignore[reportCallIssue]
    yield memory
    tracing.shutdown()


def _spans(exporter: InMemorySpanExporter) -> list[ReadableSpan]:
    tracing.flush()
    return list(exporter.get_finished_spans())


def test_clean_keeps_only_allowlisted_scalars() -> None:
    out = tracing.clean(
        {
            "gen_ai.usage.input_tokens": 12,
            "janus.agent": "x" * 500,
            "prompt": "<html>secret page</html>",
            "url": "https://example.com/private",
            "janus.step": None,
            "langfuse.observation.cost_details": {"total": 0.001},
            "langfuse.observation.usage_details": {"text": "y" * 500},
        }
    )
    assert out == {
        "gen_ai.usage.input_tokens": 12,
        "janus.agent": "x" * tracing.MAX_STRING,
        "langfuse.observation.cost_details": '{"total":0.001}',
    }


def test_off_without_keys() -> None:
    tracing.shutdown()
    settings = Settings(_env_file=None)  # pyright: ignore[reportCallIssue]
    assert not tracing.enabled(settings) and not tracing.configure(settings)
    with tracing.scan_trace("s1", {}) as root, tracing.span("step.x") as child:
        assert root is None and child is None


def test_keys_enable_the_otlp_exporter(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_exporter(**kw: Any) -> str:
        seen.update(kw)
        return "exporter"

    monkeypatch.setattr(tracing, "OTLPSpanExporter", fake_exporter)
    settings = Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        langfuse_public_key="pk-lf-test",
        langfuse_secret_key="placeholder",  # noqa: S106 (a fake value for the header test)
        langfuse_host="https://langfuse.invalid/",
    )
    assert tracing.enabled(settings)
    assert tracing._exporter(settings) == "exporter"  # pyright: ignore[reportPrivateUsage]
    assert seen["endpoint"] == "https://langfuse.invalid/api/public/otel/v1/traces"
    assert seen["headers"] == {"Authorization": "Basic cGstbGYtdGVzdDpwbGFjZWhvbGRlcg=="}


@pytest.mark.browser
async def test_scan_trace_tree_and_no_page_content(
    exporter: InMemorySpanExporter,
    fixture_base_url: str,
    tool_settings: Settings,
    tmp_path: Any,
) -> None:
    from tests.test_cassette_replay import (
        _replay_settings,  # pyright: ignore[reportPrivateUsage]
    )

    url = f"{fixture_base_url}/01-form-labels.html"
    state = await run_scan(
        url,
        settings=_replay_settings(tool_settings).model_copy(update={"evidence_dir": tmp_path}),
        page_budget=1,
        emit=Events(),
        router=NoNetworkRouter(),
    )
    spans = _spans(exporter)
    names = [s.name for s in spans]
    [root] = [s for s in spans if s.name == "scan"]
    assert root.parent is None and root.attributes is not None
    assert root.attributes["langfuse.session.id"] == state.scan_id
    assert root.attributes["janus.scan.status"] == "completed"
    assert root.attributes["janus.scan.requests"] == state.usage.total.requests  # type: ignore[union-attr]

    # one trace; steps under the scan, agents under steps, generations under agents
    assert {s.context.trace_id for s in spans if s.context} == {root.context.trace_id}  # type: ignore[union-attr]
    for step in ("plan", "detect", "author_fixes", "verify_fixes", "write_report"):
        assert f"step.{step}" in names
    assert any(n.startswith("tool.") for n in names)
    by_id = {s.context.span_id: s for s in spans if s.context}
    generations = [s for s in spans if s.name.startswith("llm.")]
    assert generations
    for gen in generations:
        attrs = gen.attributes or {}
        assert attrs["langfuse.observation.type"] == "generation"
        assert attrs["janus.llm.replayed"] is True
        assert int(attrs["gen_ai.usage.input_tokens"]) > 0  # type: ignore[arg-type]
        parent = by_id[gen.parent.span_id]  # type: ignore[union-attr]
        assert parent.name.startswith("agent.")

    page = (fixtures_dir() / "01-form-labels.html").read_text(encoding="utf-8")
    for s in spans:
        attrs = dict(s.attributes or {})
        assert set(attrs) <= tracing.ALLOWED_ATTRIBUTES, s.name
        for value in attrs.values():
            text = str(value)
            assert fixture_base_url not in text and "127.0.0.1" not in text
            assert "<" not in text  # no markup
            assert text not in page or len(text) < 12  # no page content (short ids are fine)
        assert not s.events  # no exception events (they carry messages)
