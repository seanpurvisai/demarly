"""An all-feature API on a real loopback port, backed by the test Postgres database."""

from __future__ import annotations

import asyncio
import socket
from contextlib import nullcontext

import httpx
import pytest
import uvicorn

from demarly.config import reset_settings
from demarly.main import create_app
from demarly.mcp.oauth import routes
from demarly.mcp.oauth.settings import reset_oauth_settings

MCP_ORIGIN = "https://mcp.e2e.example"
WEB_ORIGIN = "http://localhost:3100"


class _Server(uvicorn.Server):
    def capture_signals(self):
        return nullcontext()


@pytest.fixture
async def live_api(db, monkeypatch):
    try:
        with monkeypatch.context() as env, socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            base = f"http://127.0.0.1:{listener.getsockname()[1]}"
            for key, value in {
                "DEMARLY_FEATURES": "",
                "PUBLIC_API_URL": base,
                "PUBLIC_WEB_URL": WEB_ORIGIN,
                "MCP_ORIGINS": MCP_ORIGIN,
                "JOBS_WORKER": "true",
                "JOBS_POLL_INTERVAL": "0.05",
            }.items():
                env.setenv(key, value)
            reset_settings()
            reset_oauth_settings()
            routes.reset_rate_limits()
            app = create_app()
            server = _Server(uvicorn.Config(app, lifespan="on", log_level="warning", access_log=False))
            serve = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(15):
                    while not server.started:
                        if serve.done():
                            serve.result()
                        await asyncio.sleep(0.02)
                async with httpx.AsyncClient(base_url=base, timeout=10, trust_env=False) as http:
                    yield http
            finally:
                server.should_exit = True
                await asyncio.wait_for(serve, timeout=15)
    finally:
        routes.reset_rate_limits()
        reset_oauth_settings()
        reset_settings()
