"""Fixtures for the connectors package. Every test runs with a fresh FakeProvider."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from typing import Any
from uuid import UUID

import pytest

from demarly import events
from demarly.core import links as links_core
from demarly.features.connectors import service
from demarly.features.connectors.fake_provider import FakeProvider
from demarly.features.connectors.provider import set_provider
from demarly.testing import make_mcp_context

RETURN_URL = "http://127.0.0.1:3100/connectors"


@pytest.fixture(autouse=True)
def fake_provider() -> Iterator[FakeProvider]:
    provider = FakeProvider()
    previous = set_provider(provider)
    try:
        yield provider
    finally:
        set_provider(previous)


@pytest.fixture
def connect(db: Any, tenant: UUID) -> Callable[..., Awaitable[dict]]:
    """`conn = await connect("mail", mode="read_write", tenant_id=None)` connects a fake app."""

    async def factory(
        toolkit: str = "mail", *, tenant_id: UUID | None = None, mode: str | None = None, tools: list[str] | None = None
    ) -> dict:
        tid = tenant_id or tenant
        conn, _ = await service.start_connection(tid, toolkit, RETURN_URL)
        if mode is not None:
            conn = await service.set_tool_mode(tid, UUID(conn["id"]), mode, tools)
        return conn

    return factory


@pytest.fixture
def grant(db: Any, tenant: UUID) -> Callable[..., Awaitable[dict]]:
    async def factory(link: dict, toolkit: str, mode: str, tools: list[str] | None = None) -> dict:
        return await service.put_grant(
            link["tenant_id"],
            link_id=link["id"],
            resource_type="connector",
            resource_key=toolkit,
            mode=mode,
            tools=tools,
        )

    return factory


@pytest.fixture
def set_write_policy(db: Any) -> Callable[..., Awaitable[dict]]:
    async def factory(link: dict, policy: str) -> dict:
        config = {**(link.get("config") or {}), "write_policy": policy}
        return await links_core.update_link(link["tenant_id"], link["id"], config=config)

    return factory


@pytest.fixture
def ctx_for() -> Callable[..., Any]:
    """`ctx = ctx_for(link, scopes=None)`: an MCP context for a real link (scopes default to the link's)."""

    def factory(link: dict, scopes: list[str] | None = None) -> Any:
        return make_mcp_context(
            link["tenant_id"],
            link_id=link["id"],
            public_id=link["public_id"],
            scopes=link["scopes"] if scopes is None else scopes,
        )

    return factory


async def _next_event(sub: events.Subscription, name: str, timeout: float = 5.0) -> events.Event:
    while True:
        event = await sub.get(timeout=timeout)
        if event.event == name:
            return event


@pytest.fixture
def next_event() -> Callable[..., Awaitable[events.Event]]:
    """`event = await next_event(sub, "approval")`: the next event with that name, skipping others."""
    return _next_event
