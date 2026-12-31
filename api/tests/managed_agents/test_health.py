from uuid import UUID, uuid4

import pytest

from demarly.features.handoffs import dispatch, managed_runs
from demarly.features.managed_agents import jobs
from demarly.features.managed_agents.provider import FAKE_STEP_ENV, FakeProvider, ProviderError
from tests.managed_agents.test_dispatch import create_agent, queue_handoff


@pytest.fixture(autouse=True)
def fake_runtime(monkeypatch):
    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    monkeypatch.setenv(FAKE_STEP_ENV, "0")


async def binding(db, tenant, agent):
    return await db.fetchrow(
        """
        SELECT m.state, m.operation_id, m.sandbox_id, m.error_code, a.status, a.last_seen_at
        FROM managed_agents m JOIN agents a ON a.tenant_id=m.tenant_id AND a.id=m.agent_id
        WHERE m.tenant_id=$1 AND m.agent_id=$2
        """,
        tenant,
        UUID(agent),
    )


async def due(db, tenant):
    assert await db.execute_count(
        "UPDATE jobs SET run_at=now() WHERE tenant_id=$1 AND kind=$2 AND status='queued'",
        tenant,
        jobs._RECHECK,
    ) == 1


async def test_health_interruption_during_work(client, db, tenant, monkeypatch, drain_jobs):
    agent = await create_agent(client, drain_jobs)
    peer = await create_agent(client, drain_jobs, "Peer")
    await jobs.check_ready_agents()
    active = await queue_handoff(client, agent)
    await dispatch.run_dispatch(tenant, active)
    await managed_runs.submit(tenant, active)
    follower = await queue_handoff(client, agent)
    await dispatch.run_dispatch(tenant, follower)
    independent = await queue_handoff(client, peer)
    before = await binding(db, tenant, agent)
    before_peer = await binding(db, tenant, peer)
    assert before["status"] == "working"
    original = FakeProvider.command
    probes = []

    async def command(self, sandbox_id, operation, payload):
        if operation == "health" and sandbox_id == before["sandbox_id"]:
            probes.append(sandbox_id)
            if len(probes) == 1:
                raise ProviderError("sandbox_unreachable", status=502, retryable=True, ambiguous=True)
        return await original(self, sandbox_id, operation, payload)

    monkeypatch.setattr(FakeProvider, "command", command)
    await jobs.check_ready_agents()
    assert await binding(db, tenant, agent) == before
    assert (await binding(db, tenant, peer))["last_seen_at"] > before_peer["last_seen_at"]
    assert await managed_runs.sync_once(tenant, active)
    await due(db, tenant)
    await drain_jobs()
    after = await binding(db, tenant, agent)
    assert len(probes) == 2 and after["last_seen_at"] > before["last_seen_at"]
    assert after == {**before, "last_seen_at": after["last_seen_at"], "status": "ready"}
    for handoff in (active, follower, independent):
        assert (await client.get(f"/api/handoffs/{handoff}")).json()["state"] == "done"


@pytest.mark.parametrize("recovers", [True, False])
async def test_health_rechecks_are_bounded(client, db, tenant, monkeypatch, drain_jobs, recovers):
    agent = await create_agent(client, drain_jobs)
    before = await binding(db, tenant, agent)
    original = FakeProvider.command
    calls = 0

    async def unreachable(self, sandbox_id, operation, payload):
        nonlocal calls
        assert operation == "health"
        calls += 1
        if recovers and calls > 1:
            health = await original(self, sandbox_id, operation, payload)
            return {**health, "ready": False, "reason": "engine_starting"} if calls == 2 else health
        raise ProviderError("runtime_unreachable", retryable=True)

    monkeypatch.setattr(FakeProvider, "command", unreachable)
    await jobs.check_ready_agents()
    await jobs.check_ready_agents()
    assert calls == 1
    await due(db, tenant)
    await drain_jobs()
    assert await binding(db, tenant, agent) == before
    await due(db, tenant)
    await drain_jobs()
    assert calls == 3
    if recovers:
        after = await binding(db, tenant, agent)
        assert after["last_seen_at"] is not None and after == {**before, "last_seen_at": after["last_seen_at"]}
        return
    await jobs.check_ready_agents()
    assert calls == 3
    failed = await binding(db, tenant, agent)
    assert (failed["state"], failed["status"], failed["error_code"]) == ("failed", "offline", "runtime_unreachable")
    assert failed["operation_id"] != before["operation_id"]
    op = await client.get(f"/api/managed-agents/operations/{before['operation_id']}")
    assert op.json()["state"] == "done"


@pytest.mark.parametrize("action", ["stop", "restart", "delete"])
async def test_health_recheck_cannot_follow_a_lifecycle_change(client, db, tenant, monkeypatch, drain_jobs, action):
    agent = await create_agent(client, drain_jobs)
    original = FakeProvider.command
    probes = 0

    async def command(self, sandbox_id, operation, payload):
        nonlocal probes
        if operation == "health":
            probes += 1
            if probes == 1:
                raise ProviderError("runtime_unreachable", retryable=True)
        return await original(self, sandbox_id, operation, payload)

    monkeypatch.setattr(FakeProvider, "command", command)
    await jobs.check_ready_agents()
    path = f"/api/managed-agents/{agent}"
    response = await client.delete(path) if action == "delete" else await client.post(f"{path}/{action}")
    assert response.status_code == 202
    await drain_jobs()
    before = await binding(db, tenant, agent)
    assert before["state"] == {"stop": "stopped", "restart": "ready", "delete": "deleted"}[action]
    await due(db, tenant)
    await drain_jobs()
    assert await binding(db, tenant, agent) == before
    assert probes == (2 if action == "restart" else 1)


async def test_health_binding_mismatch_is_immediate(client, db, tenant, monkeypatch, drain_jobs):
    agent = await create_agent(client, drain_jobs)

    async def wrong_agent(self, sandbox_id, operation, payload):
        return {"agent_id": str(uuid4())}

    monkeypatch.setattr(FakeProvider, "command", wrong_agent)
    await jobs.check_ready_agents()
    failed = await binding(db, tenant, agent)
    assert failed["state"] == "failed" and failed["error_code"] == "runtime_binding_mismatch"


async def test_backoff_beyond_one_sweep_respects_provider_delay(client, db, tenant, monkeypatch, drain_jobs):
    agent = await create_agent(client, drain_jobs)
    before = await binding(db, tenant, agent)

    async def throttled(self, sandbox_id):
        raise ProviderError("rate_limited", status=429, retryable=True, retry_after=60)

    with monkeypatch.context() as patch:
        patch.setattr(FakeProvider, "status", throttled)
        await jobs.check_ready_agents()
        await jobs.check_ready_agents()
    assert await binding(db, tenant, agent) == before
    (queued,) = await db.fetch(
        "SELECT run_at >= created_at + interval '60 seconds' AS delayed FROM jobs "
        "WHERE tenant_id=$1 AND kind=$2 AND status='queued'",
        tenant, jobs._RECHECK,
    )
    assert queued["delayed"]
    await due(db, tenant)
    await drain_jobs()
    after = await binding(db, tenant, agent)
    assert after["state"] == "ready" and after["operation_id"] == before["operation_id"]
