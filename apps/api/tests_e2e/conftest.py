"""Browser e2e tests of the web app (apps/web) against the running compose stack.

Run with `bash scripts/e2e_web.sh` (it starts the stack with a worker that replays recorded LLM
responses, so no provider is called). Collected only from this directory and only when
E2E_WEB=1; the default `pytest` run (testpaths = tests) never sees them.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from playwright.async_api import Browser, async_playwright

from janus.core.config import Settings
from tests_e2e.forward import forward

WEB = "http://localhost:3000"
API = "http://localhost:8000"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    if os.environ.get("E2E_WEB") == "1":
        return
    skip = pytest.mark.skip(reason="set E2E_WEB=1 (scripts/e2e_web.sh) to run the web e2e tests")
    for item in items:
        item.add_marker(skip)


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings(_env_file=None)  # pyright: ignore[reportCallIssue]


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def browser() -> AsyncIterator[Browser]:
    async with (
        forward({3000: ("web", 3000), 8000: ("api", 8000)}),
        async_playwright() as p,
    ):
        b = await p.chromium.launch()
        try:
            yield b
        finally:
            await b.close()
