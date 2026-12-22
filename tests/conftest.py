"""Shared pytest fixtures for local aiohttp mock servers and temp repositories."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass

import pytest
from aiohttp import web


@dataclass
class LocalServer:
    host: str
    port: int

    @property
    def http_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def ws_url(self) -> str:
        return f"ws://{self.host}:{self.port}"


@pytest.fixture
async def start_app() -> AsyncIterator[Callable[[web.Application], AsyncIterator[LocalServer]]]:
    runners: list[web.AppRunner] = []

    async def _start(app: web.Application) -> LocalServer:
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        runners.append(runner)
        sock = site._server.sockets[0]  # type: ignore[union-attr]
        host, port = sock.getsockname()[:2]
        return LocalServer(host=host, port=port)

    yield _start

    for runner in runners:
        await runner.cleanup()
