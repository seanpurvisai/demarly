"""Helpers shared by the orchestration tests (handoffs, desk, mailbox adapter)."""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from demarly import db
from demarly.adapters.base import (
    AdapterCapabilities,
    AdapterTestContext,
    AdapterTestResult,
    DispatchContext,
    DispatchResult,
    StopContext,
    StopResult,
)
from demarly.ids import new_public_id
from demarly.testing import make_mcp_context


async def make_agent(
    tenant_id: UUID,
    *,
    name: str = "Hermes",
    link: dict | None = None,
    adapter_type: str = "mailbox",
    status: str = "ready",
    reports_to: UUID | None = None,
    adapter_config: dict | None = None,
    is_orchestrator: bool = False,
) -> dict:
    """An `agents` row, inserted directly (the agents package is faked in these tests)."""
    row = await db.fetchrow(
        """
        INSERT INTO agents (tenant_id, public_id, link_id, name, status, adapter_type, adapter_config,
                            reports_to, is_orchestrator)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
        RETURNING *
        """,
        tenant_id,
        new_public_id("agt"),
        link["id"] if link else None,
        name,
        status,
        adapter_type,
        adapter_config or {},
        reports_to,
        is_orchestrator,
    )
    assert row is not None
    return row


def link_ctx(link: dict, scopes: list[str] | None = None):
    """An MCP context for calling tool handlers as this link."""
    return make_mcp_context(
        link["tenant_id"],
        link_id=link["id"],
        public_id=link["public_id"],
        scopes=scopes or ["handoffs:work", "handoffs:delegate"],
    )


async def state_of(tenant_id: UUID, handoff_id: UUID) -> str:
    return await db.fetchval("SELECT state FROM handoffs WHERE tenant_id = $1 AND id = $2", tenant_id, handoff_id)


async def row_of(tenant_id: UUID, handoff_id: UUID) -> dict:
    row = await db.fetchrow("SELECT * FROM handoffs WHERE tenant_id = $1 AND id = $2", tenant_id, handoff_id)
    assert row is not None
    return row


async def events_of(tenant_id: UUID, handoff_id: UUID) -> list[dict]:
    return await db.fetch(
        "SELECT seq, kind, data FROM handoff_events WHERE tenant_id = $1 AND handoff_id = $2 ORDER BY seq",
        tenant_id,
        handoff_id,
    )


async def messages_of(tenant_id: UUID, thread_id: UUID) -> list[dict]:
    return await db.fetch(
        "SELECT seq, kind, author_type, body, data FROM messages WHERE tenant_id = $1 AND thread_id = $2 ORDER BY seq",
        tenant_id,
        thread_id,
    )


Script = Callable[[DispatchContext], Awaitable[DispatchResult]]


async def _done(ctx: DispatchContext) -> DispatchResult:
    return DispatchResult("done", output={"text": "ok"})


PUSH_CAPABILITIES = AdapterCapabilities(
    can_wake=True, can_stream=True, can_cancel=True, reports_cost=True, keeps_session=True, can_ask=True
)


@dataclass
class ScriptedAdapter:
    """A push adapter whose `dispatch` runs a script. Register with `override_adapter("runs_http", ...)`."""

    script: Script = _done
    confirm_stop: bool = True
    type: str = "runs_http"
    capabilities: AdapterCapabilities = PUSH_CAPABILITIES
    contexts: list[DispatchContext] = field(default_factory=list)
    stops: list[StopContext] = field(default_factory=list)
    nudges: list[tuple[StopContext, str]] = field(default_factory=list)

    def config_schema(self) -> list:
        return []

    async def test(self, ctx: AdapterTestContext) -> AdapterTestResult:
        return AdapterTestResult(True, "ok")

    async def dispatch(self, ctx: DispatchContext) -> DispatchResult:
        self.contexts.append(ctx)
        return await self.script(ctx)

    async def stop(self, ctx: StopContext) -> StopResult:
        self.stops.append(ctx)
        return StopResult(confirmed=self.confirm_stop, message="Stopped on the agent." if self.confirm_stop else "")

    async def nudge(self, ctx: StopContext, reason: str) -> None:
        self.nudges.append((ctx, reason))


@dataclass
class WakeServer:
    url: str
    status: int = 200
    requests: list[dict[str, Any]] = field(default_factory=list)


@asynccontextmanager
async def wake_server(status: int = 200) -> AsyncIterator[WakeServer]:
    """A real HTTP server on 127.0.0.1 that records each request and answers with `server.status`."""
    state = WakeServer(url="", status=status)

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            method, path, _ = lines[0].split(" ", 2)
            headers = {}
            for line in lines[1:]:
                if ":" in line:
                    key, value = line.split(":", 1)
                    headers[key.strip().lower()] = value.strip()
            body = await reader.readexactly(int(headers.get("content-length", "0")))
            state.requests.append(
                {"method": method, "path": path, "headers": headers, "raw": body, "json": json.loads(body or b"{}")}
            )
            payload = b'{"status":"ok"}'
            writer.write(
                f"HTTP/1.1 {state.status} X\r\nContent-Type: application/json\r\n"
                f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode()
                + payload
            )
            await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    state.url = f"http://127.0.0.1:{port}/wake"
    try:
        yield state
    finally:
        server.close()
        await server.wait_closed()


def closed_port_url() -> str:
    """A URL on 127.0.0.1 where nothing listens."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return f"http://127.0.0.1:{port}/wake"


async def set_wake(link: dict, url: str, key: str | None = "wake-secret") -> dict:
    """Configure the wake webhook on a link the way the agents package stores it."""
    from demarly import secrets as secret_store

    row = await db.fetchrow(
        "UPDATE agent_links SET wake = $3 WHERE tenant_id = $1 AND id = $2 RETURNING *",
        link["tenant_id"],
        link["id"],
        {"url": url},
    )
    assert row is not None
    if key is not None:
        await secret_store.put_secret(link["tenant_id"], f"link/{link['id']}/wake_key", key)
    return row


def decode_frame(frame) -> dict:
    """One encoded SSE frame as {id, event, data}."""
    out: dict = {}
    for line in frame.encode().decode("utf-8").splitlines():
        if line.startswith(":"):
            out["comment"] = line[1:].strip()
        elif ": " in line:
            key, value = line.split(": ", 1)
            out[key] = value
    if "data" in out:
        out["data"] = json.loads(out["data"])
    return out


async def collect_frames(stream, count: int, timeout: float = 5.0) -> list[dict]:
    frames = []
    async with asyncio.timeout(timeout):
        while len(frames) < count:
            frames.append(decode_frame(await stream.__anext__()))
    return frames
