"""Fixtures shared by the handoff and Desk tests (imported by both conftest files).

The mailbox adapter is imported inside the fixture, not at module level, and installed with
`override_adapter` for the duration of each test, so these tests leave the adapter registry as
they found it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from uuid import UUID

import pytest

import demarly.features.desk.jobs
import demarly.features.handoffs.jobs
import demarly.features.handoffs.tools  # noqa: F401  (registers the job handlers and tools)
from demarly.features.desk import service as desk
from demarly.testing import override_adapter, override_service
from tests.handoffs.support import make_agent


@pytest.fixture(autouse=True)
def mailbox_adapter(db) -> Iterator[object]:
    from demarly.adapters.mailbox import MailboxAdapter

    with override_adapter("mailbox", MailboxAdapter()) as adapter:
        yield adapter


@pytest.fixture(autouse=True)
def status_calls(db) -> Iterator[list[tuple[UUID, str]]]:
    """Fake `agents.service.set_agent_status` (the agents package is built in parallel): records the
    calls and writes the status like the real one."""
    from demarly import db as _db

    calls: list[tuple[UUID, str]] = []

    async def fake(tenant_id: UUID, agent_id: UUID, status: str) -> None:
        calls.append((agent_id, status))
        await _db.execute("UPDATE agents SET status = $3 WHERE tenant_id = $1 AND id = $2", tenant_id, agent_id, status)

    with override_service("demarly.features.agents.service.set_agent_status", fake):
        yield calls


@pytest.fixture
async def link(make_link) -> dict:
    return await make_link(label="Mailbox link")


@pytest.fixture
async def agent(tenant: UUID, link: dict) -> dict:
    return await make_agent(tenant, name="Hermes", link=link)


@pytest.fixture
async def thread(tenant: UUID) -> dict:
    return await desk.create_thread(tenant, title="Launch plan")


@pytest.fixture
def new_agent(tenant: UUID) -> Callable[..., Awaitable[dict]]:
    async def factory(**kwargs) -> dict:
        return await make_agent(kwargs.pop("tenant_id", tenant), **kwargs)

    return factory


@pytest.fixture
async def hub(event_hub) -> AsyncIterator[object]:
    yield event_hub
