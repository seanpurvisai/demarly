from uuid import UUID, uuid4

import pytest

from demarly.features.handoffs import dispatch, managed_runs
from demarly.features.managed_agents.provider import FAKE_STEP_ENV, FakeProvider, ProviderError


async def create_agent(client, drain_jobs, name="Research"):
    response = await client.post(
        "/api/managed-agents",
        headers={"Idempotency-Key": str(uuid4())},
        json={"name": name, "model_id": "demo-grok", "color": "lime"},
    )
    assert response.status_code == 202, response.text
    agent_id = response.json()["agent_id"]
    pending = await client.post("/api/handoffs", json={"agent_id": agent_id, "title": "Too soon"})
    assert pending.status_code == 409, pending.text
    await drain_jobs()
    detail = await client.get(f"/api/agents/{agent_id}")
    assert detail.json()["managed"]["state"] == "ready"
    return agent_id


async def queue_handoff(client, agent_id, thread_id=None):
    response = await client.post(
        "/api/handoffs",
        json={"agent_id": agent_id, "title": "Review our notes", "brief": "Write a summary", "thread_id": thread_id},
    )
    assert response.status_code == 201, response.text
    return UUID(response.json()["id"])


async def test_managed_agent_via_desk(client, db, tenant, drain_jobs, monkeypatch):
    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    monkeypatch.setenv(FAKE_STEP_ENV, "0")
    agent = await create_agent(client, drain_jobs)
    thread = (await client.post("/api/desk/threads", json={"title": "Review"})).json()
    response = await client.post(
        f"/api/desk/threads/{thread['id']}/messages", json={"text": "@Research summarize our notes"}
    )
    assert response.is_success, response.text
    await drain_jobs()
    cards = (await client.get(f"/api/handoffs?thread_id={thread['id']}")).json()
    assert len(cards) == 1 and cards[0]["agent_id"] == agent, cards
    handoff = cards[0]
    assert handoff["state"] == "done", handoff
    assert "demo-grok" in handoff["result"]["summary"]
    result = await client.get(f"/api/handoffs/{handoff['id']}/events")
    events = result.json()
    assert sum(e["kind"] == "result" for e in events) == 1
    assert (
        await db.fetchval(
            "SELECT count(*) FROM managed_agent_runs WHERE tenant_id=$1 AND finished_at IS NOT NULL", tenant
        )
        == 1
    )


@pytest.mark.parametrize("after_recovery_deadline", [False, True])
async def test_lost_start_ack_preserves_model_and_replays_one_result(
    client, db, tenant, other_tenant, drain_jobs, monkeypatch, after_recovery_deadline
):
    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    monkeypatch.setenv(FAKE_STEP_ENV, "0")
    agent = await create_agent(client, drain_jobs)
    thread = (await client.post("/api/desk/threads", json={"title": "Review"})).json()["id"]
    handoff = await queue_handoff(client, agent, thread)
    await dispatch.run_dispatch(tenant, handoff)

    original = FakeProvider.command
    lost = False

    async def command(self, sandbox_id, operation, payload):
        nonlocal lost
        reply = await original(self, sandbox_id, operation, payload)
        if not lost and operation == "start_run":
            lost = True
            raise ProviderError("connection_lost", retryable=True)
        return reply

    monkeypatch.setattr(FakeProvider, "command", command)
    with pytest.raises(ProviderError, match="connection_lost"):
        await managed_runs.sync_once(tenant, handoff)
    assert await managed_runs.sync_once(other_tenant, handoff)
    if after_recovery_deadline:
        await db.execute(
            """
            UPDATE managed_agent_runs SET created_at = now() - interval '16 minutes'
            WHERE tenant_id=$1 AND handoff_id=$2
            """,
            tenant,
            handoff,
        )
    assert (await client.patch(f"/api/managed-agents/{agent}", json={"model_id": "demo-claude"})).is_success
    assert await managed_runs.sync_once(tenant, handoff)
    assert await managed_runs.sync_once(tenant, handoff)
    first = (await client.get(f"/api/handoffs/{handoff}")).json()
    assert first["state"] == "done"
    assert "demo-grok" in first["result"]["summary"]
    events = (await client.get(f"/api/handoffs/{handoff}/events")).json()
    assert sum(e["kind"] == "result" for e in events) == 1

    next_handoff = await queue_handoff(client, agent, thread)
    await drain_jobs()
    second = (await client.get(f"/api/handoffs/{next_handoff}")).json()
    assert second["state"] == "done"
    assert "demo-claude" in second["result"]["summary"]
    sessions = await db.fetch(
        "SELECT session_id, config_revision FROM managed_agent_runs WHERE tenant_id=$1 ORDER BY config_revision",
        tenant,
    )
    assert [r["config_revision"] for r in sessions] == [1, 2]
    assert sessions[0]["session_id"] != sessions[1]["session_id"]


async def test_managed_cancel_when_start_reply_is_lost(client, db, tenant, drain_jobs, monkeypatch):
    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    monkeypatch.setenv(FAKE_STEP_ENV, "20")
    agent = await create_agent(client, drain_jobs)
    handoff = await queue_handoff(client, agent)
    await dispatch.run_dispatch(tenant, handoff)
    original = FakeProvider.command

    async def command(self, sandbox_id, operation, payload):
        reply = await original(self, sandbox_id, operation, payload)
        if operation == "start_run":
            raise ProviderError("connection_lost", retryable=True)
        return reply

    monkeypatch.setattr(FakeProvider, "command", command)
    with pytest.raises(ProviderError, match="connection_lost"):
        await managed_runs.sync_once(tenant, handoff)
    blocked_stop = await client.post(f"/api/managed-agents/{agent}/stop")
    assert blocked_stop.status_code == 409
    cancelled = await client.post(f"/api/handoffs/{handoff}/cancel")
    assert cancelled.json()["state"] == "cancelled", cancelled.text
    receipt = await db.fetchrow(
        "SELECT acknowledged_at,finished_at FROM managed_agent_runs WHERE tenant_id=$1 AND handoff_id=$2",
        tenant,
        handoff,
    )
    assert receipt["acknowledged_at"] is None and receipt["finished_at"] is not None
    await drain_jobs()
