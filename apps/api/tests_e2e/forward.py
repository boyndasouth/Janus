"""Forward localhost ports to compose services, so a browser inside the api container sees the
web app exactly as a person on the host does: the page at http://localhost:3000 calls the API
at http://localhost:8000 (NEXT_PUBLIC_API_URL), and CORS sees the usual origin."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        writer.close()


@asynccontextmanager
async def forward(routes: dict[int, tuple[str, int]]) -> AsyncGenerator[None]:
    """Listen on 127.0.0.1:<port> for each route and pipe connections to (host, port)."""
    servers: list[asyncio.Server] = []
    for port, (host, target) in routes.items():

        async def handle(
            r: asyncio.StreamReader, w: asyncio.StreamWriter, host: str = host, target: int = target
        ) -> None:
            try:
                ur, uw = await asyncio.open_connection(host, target)
            except OSError:
                w.close()
                return
            await asyncio.gather(_pipe(r, uw), _pipe(ur, w))

        servers.append(await asyncio.start_server(handle, "127.0.0.1", port))
    try:
        yield
    finally:
        for server in servers:
            server.close()
