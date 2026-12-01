"""CLI `raw` + emit_event."""

from __future__ import annotations

import pytest

from curbcut.cli import main, raw_audit, render
from curbcut.core.config import Settings
from curbcut.core.events import ScanEvent, emit_event, set_event_sink


async def test_emit_event_uses_sink() -> None:
    seen: list[ScanEvent] = []

    async def sink(event: ScanEvent) -> None:
        seen.append(event)

    set_event_sink(sink)
    try:
        await emit_event("scan-1", "tool.started", "auditor", {"tool": "run_axe"})
    finally:
        set_event_sink(None)
    assert [(e.scan_id, e.type, e.agent, e.payload) for e in seen] == [
        ("scan-1", "tool.started", "auditor", {"tool": "run_axe"})
    ]


@pytest.mark.browser
async def test_raw_audit_on_fixture(fixture_base_url: str, tool_settings: Settings) -> None:
    seen: list[str] = []

    async def sink(event: ScanEvent) -> None:
        seen.append(f"{event.agent}:{event.type}")

    set_event_sink(sink)
    try:
        report = await raw_audit(
            f"{fixture_base_url}/03-focus-trap-modal.html",
            settings=tool_settings,
            scan_id="t",
        )
    finally:
        set_event_sink(None)
    text = render(report)
    assert "focus_trap (2.1.2)" in text
    assert "#nav-home  'Home'  focus INVISIBLE" in text
    assert "not a conformance claim" in text
    for banned in ("compliant", "fully accessible", "ADA certified"):
        assert banned not in text.lower()
    assert seen == [
        "auditor:tool.started",
        "auditor:tool.finished",
        "screen_reader:tool.started",
        "screen_reader:tool.finished",
        "keyboard:tool.started",
        "keyboard:tool.finished",
    ]


@pytest.mark.parametrize("url", ["http://169.254.169.254/", "file:///etc/passwd"])
def test_cli_rejects_unsafe_url(url: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["raw", url, "--quiet"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error: ")
