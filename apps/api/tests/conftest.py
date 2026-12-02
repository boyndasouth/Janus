from __future__ import annotations

import os
import threading
from collections.abc import AsyncIterator, Generator, Iterator
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio
from playwright.async_api import Browser

from curbcut.core.config import Settings
from curbcut.tools.browser import launch_browser
from tests.expected import fixtures_dir

# Compose injects the developer's .env into the container. Tests must not depend on it, and
# must never see real API keys: drop every Settings variable and *_API_KEY before tests run.
for _name in list(os.environ):
    if _name.lower() in Settings.model_fields or _name.endswith("_API_KEY"):
        del os.environ[_name]


class _QuietHandler(SimpleHTTPRequestHandler):
    """Static fixture server plus `/__redirect?to=<url>` (302) for SSRF redirect tests."""

    def do_GET(self) -> None:
        parts = urlsplit(self.path)
        if parts.path == "/__redirect":
            target = parse_qs(parts.query).get("to", ["/"])[0]
            self.send_response(302)
            self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        super().do_GET()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        pass


@contextmanager
def _serve(directory: Path) -> Generator[str]:
    handler = partial(_QuietHandler, directory=str(directory))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(scope="session")
def fixture_base_url() -> Iterator[str]:
    """Serve fixtures/ on an ephemeral loopback port for the whole test session."""
    with _serve(fixtures_dir()) as url:
        yield url


@pytest.fixture(scope="session")
def site_base_url() -> Iterator[str]:
    """Serve the crawl mini-site (fixtures/site) from its own root."""
    with _serve(fixtures_dir() / "site") as url:
        yield url


@pytest.fixture(scope="session")
def tool_settings() -> Settings:
    """Settings for tool tests: the loopback fixture server is dev-allowlisted (tests only)."""
    return Settings(_env_file=None, ssrf_dev_allow_hosts=["127.0.0.1"])  # pyright: ignore[reportCallIssue]


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def browser() -> AsyncIterator[Browser]:
    async with launch_browser() as b:
        yield b


@pytest.fixture(autouse=True)
def _reset_quota_watcher() -> Iterator[None]:
    """The daily-quota watcher is process-wide; keep tests independent."""
    from curbcut.llm.quota import WATCHER

    WATCHER.clear()
    yield
    WATCHER.clear()
