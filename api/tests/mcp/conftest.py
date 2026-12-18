"""Fixtures for the MCP endpoint: a real uvicorn server on a free port running an app that loads
only the `mcp` extension, with a small set of test tools in an isolated registry."""

from __future__ import annotations

import asyncio
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, nullcontext
from dataclasses import dataclass
from typing import Any

import httpx
import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from pydantic import BaseModel, Field

from demarly.config import get_settings
from demarly.mcp import registry
from demarly.mcp import server as mcp_server_module
from demarly.mcp.registry import McpContext, McpToolError, mcp_tool
from demarly.testing import isolated_registries

ACCEPT = "application/json, text/event-stream"


class EchoArgs(BaseModel):
    text: str = Field(min_length=1)
    times: int = Field(default=1, ge=1, le=5)


class SleepArgs(BaseModel):
    seconds: float = 5.0


def register_test_tools() -> None:
    @mcp_tool(name="t_echo", scope="kb:read", read_only=True, description="Echo text back.")
    async def t_echo(ctx: McpContext, args: EchoArgs) -> dict:
        return {"echo": args.text * args.times, "tenant": ctx.tenant_id, "link": ctx.link.public_id}

    @mcp_tool(name="t_write", scope="kb:write", description="Needs kb:write.")
    async def t_write(ctx: McpContext) -> dict:
        return {"written": True}

    @mcp_tool(name="t_missing", scope="kb:read", description="Always raises a tool error.")
    async def t_missing(ctx: McpContext) -> dict:
        raise McpToolError("no_results", "Nothing matched.", data={"hint": "try another query"})

    @mcp_tool(name="t_crash", scope="kb:read", description="Raises an unexpected exception.")
    async def t_crash(ctx: McpContext) -> dict:
        raise RuntimeError("boom: internal detail that must not leak")

    @mcp_tool(name="t_list", scope="kb:read", description="Returns a list, not an object.")
    async def t_list(ctx: McpContext) -> list:
        return [1, 2, 3]

    @mcp_tool(name="t_sleep", scope="kb:read", description="Sleeps.")
    async def t_sleep(ctx: McpContext, args: SleepArgs) -> dict:
        await asyncio.sleep(args.seconds)
        return {"slept": args.seconds}


class _QuietServer(uvicorn.Server):
    def install_signal_handlers(self) -> None:  # pragma: no cover - older uvicorn
        pass

    def capture_signals(self):  # keep pytest's own Ctrl+C handling
        return nullcontext()


@dataclass
class LiveServer:
    app: Any
    base: str

    def url(self, link_public_id: str) -> str:
        return f"{self.base}/mcp/l/{link_public_id}"

    @property
    def runtime(self) -> Any:
        return self.app.state.mcp


@pytest.fixture
async def live(db, principal) -> AsyncIterator[LiveServer]:
    """The API (features: mcp only) served by uvicorn on 127.0.0.1:<free port>."""
    from demarly.main import create_app

    with isolated_registries():
        registry._TOOLS.clear()
        mcp_server_module.register_builtin_tools()
        register_test_tools()
        app = create_app(get_settings().model_copy(update={"demarly_features": "mcp"}))
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        server = _QuietServer(uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="on", log_level="warning"))
        task = asyncio.create_task(server.serve())
        try:
            async with asyncio.timeout(15):
                while not server.started:
                    if task.done():
                        task.result()
                    await asyncio.sleep(0.02)
            yield LiveServer(app=app, base=f"http://127.0.0.1:{port}")
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, 15)


@asynccontextmanager
async def sdk_client(url: str, token: str | None, *, mode: str = "auto") -> AsyncIterator[Client]:
    """The SDK's own Streamable HTTP client with a bearer token."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with (
        httpx2.AsyncClient(headers=headers, timeout=httpx2.Timeout(10, read=30)) as http,
        Client(streamable_http_client(url, http_client=http), mode=mode) as client,
    ):
        yield client


async def rpc(
    url: str,
    token: str | None,
    method: str,
    params: dict | None = None,
    *,
    id: int | None = 1,
    headers: dict[str, str] | None = None,
    http_method: str = "POST",
) -> httpx.Response:
    """One raw JSON-RPC message over HTTP (what curl would send)."""
    sent = {"Accept": ACCEPT, "Content-Type": "application/json", **(headers or {})}
    if token is not None:
        sent["Authorization"] = f"Bearer {token}"
    message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if id is not None:
        message["id"] = id
    if params is not None:
        message["params"] = params
    async with httpx.AsyncClient(timeout=10, trust_env=False) as http:
        if http_method == "POST":
            return await http.post(url, json=message, headers=sent)
        return await http.request(http_method, url, headers=sent)


def initialize_params(version: str = "2025-11-25") -> dict:
    return {"protocolVersion": version, "capabilities": {}, "clientInfo": {"name": "pytest", "version": "1"}}
