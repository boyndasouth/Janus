from __future__ import annotations

import os
import threading
import time
from collections import Counter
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

from janus.core.config import Settings
from janus.tools.browser import launch_browser
from tests.expected import fixtures_dir

# Compose injects the developer's .env into the container. Tests must not depend on it, and
# must never see real API keys: drop every Settings variable and *_API_KEY before tests run.
for _name in list(os.environ):
    if _name.lower() in Settings.model_fields or _name.endswith("_API_KEY"):
        del os.environ[_name]


_STALL_COUNTS: Counter[str] = Counter()
_STALL_LOCK = threading.Lock()


class _QuietHandler(SimpleHTTPRequestHandler):
    """Static fixture server plus test endpoints:
    - `/__redirect?to=<url>`: 302, for SSRF redirect tests
    - `/__stall?key=<k>&stall=2,3&ms=<n>`: a small HTML page; the listed request numbers for
      key k (counted from 1) wait n ms first, for navigation-timeout tests
    - `/__slow-image?key=<k>&ms=<n>`: a page whose only image takes n ms (load event late)
    - `/__spa?key=<k>&ms=<n>`: an app shell that fetches for n ms, then renders a form
    - `/__busy?mode=text|attr|beacon`: a page busy forever (nodes, a style, image beacons)
    """

    def do_GET(self) -> None:
        parts = urlsplit(self.path)
        query = parse_qs(parts.query)
        if parts.path == "/__stall":
            key = query.get("key", [""])[0]
            with _STALL_LOCK:
                _STALL_COUNTS[key] += 1
                n = _STALL_COUNTS[key]
            stalled = {int(x) for x in query.get("stall", [""])[0].split(",") if x}
            if n in stalled:
                time.sleep(int(query.get("ms", ["0"])[0]) / 1000)
            self._html(f"<title>Stall page</title><main><h1>Request {n}</h1></main>")
            return
        if parts.path == "/__slow-image":
            key, ms = query.get("key", [""])[0], query.get("ms", ["0"])[0]
            self._html(
                "<title>Slow image</title><main><h1>Slow image</h1>"
                f'<img src="/__stall?key={key}&stall=1&ms={ms}" alt="Slow"></main>'
            )
            return
        if parts.path == "/__spa":
            # a single-page app shell: fetches its data (slow), then renders a form
            key, ms = query.get("key", [""])[0], query.get("ms", ["0"])[0]
            self._html(
                "<title>App</title><main id='app'>Loading…</main><script>"
                f"fetch('/__stall?key={key}&stall=1&ms={ms}').then(() => {{"
                "document.getElementById('app').innerHTML ="
                ' \'<h1>App</h1><form><input id="late" type="text"></form>\'; });'
                "</script>"
            )
            return
        if parts.path == "/__busy":
            # every 100 ms forever: `text` adds a node, `attr` restyles (a carousel),
            # `beacon` requests a tracking image (analytics)
            step = {
                "text": "m.append(document.createTextNode('.'))",
                "attr": "m.style.opacity = String(Math.random())",
                "beacon": "new Image().src = '/__stall?key=beacon-' + Math.random()",
            }[query.get("mode", ["text"])[0]]
            self._html(
                "<title>Busy</title><main id='m'><h1>Busy</h1></main><script>"
                f"const m = document.getElementById('m'); setInterval(() => {step}, 100);"
                "</script>"
            )
            return
        if parts.path == "/__redirect":
            target = parse_qs(parts.query).get("to", ["/"])[0]
            self.send_response(302)
            self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        super().do_GET()

    def _html(self, body: str) -> None:
        data = f'<!doctype html><html lang="en">{body}</html>'.encode()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the browser gave up on a stalled request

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
    from janus.llm.quota import WATCHER

    WATCHER.clear()
    yield
    WATCHER.clear()


@pytest.fixture(autouse=True, scope="session")
def _strict_event_types() -> Iterator[None]:
    """emit_event refuses event types missing from core/events.EVENT_TYPES during tests."""
    from janus.core import events

    events.STRICT = True
    yield
    events.STRICT = False


TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL", "")


@pytest_asyncio.fixture(loop_scope="session")
async def db_pool(tool_settings: Settings) -> AsyncIterator[Any]:
    """asyncpg pool on the compose `test-db` (skips without TEST_DATABASE_URL)."""
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL not set (compose test-db)")
    from janus.core.db import create_pool

    pool = await create_pool(tool_settings.model_copy(update={"database_url": TEST_DATABASE_URL}))
    try:
        yield pool
    finally:
        await pool.close()


@pytest_asyncio.fixture(loop_scope="session")
async def redis_client() -> AsyncIterator[Any]:
    """arq Redis on the compose `redis` service (skips without TEST_REDIS_URL). Flushed before
    each test: point TEST_REDIS_URL at a dedicated db (e.g. redis://redis:6379/15)."""
    if not TEST_REDIS_URL:
        pytest.skip("TEST_REDIS_URL not set (compose redis)")
    from arq.connections import RedisSettings, create_pool

    redis = await create_pool(RedisSettings.from_dsn(TEST_REDIS_URL))
    await redis.flushdb()  # pyright: ignore[reportUnknownMemberType]
    try:
        yield redis
    finally:
        await redis.aclose()
