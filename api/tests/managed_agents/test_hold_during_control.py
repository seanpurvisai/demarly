"""A person who holds control of an agent's computer is never raced by a new run."""

from __future__ import annotations

import asyncio
from uuid import UUID, uuid4

import pytest

from demarly.errors import Conflict
from demarly.features.agent_computer import service as computer
from demarly.features.handoffs import dispatch
from demarly.features.managed_agents.provider import FAKE_STEP_ENV, FakeProvider
from demarly.features.routines import service as routines

BASE = "/api/managed-agents"
HELD = "Waiting: someone has control of"


@pytest.fixture(autouse=True)
def fake_runtime(monkeypatch):
    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    monkeypatch.delenv("DEMARLY_COMPUTER_PROVIDER", raising=False)
    monkeypatch.setenv(FAKE_STEP_ENV, "0")


@pytest.fixture
def starts(monkeypatch) -> list[str]:
    """Every start_run the fake runtime receives."""
    seen: list[str] = []
    original = FakeProvider.command

    async def command(self, sandbox_id, operation, payload):
        if operation == "start_run":
            seen.append(payload["run_id"])
        return await original(self, sandbox_id, operation, payload)

    monkeypatch.setattr(FakeProvider, "command", command)
    return seen


async def make_agent(client, drain_jobs, name="Research") -> UUID:
    response = await client.post(
        BASE,
        headers={"Idempotency-Key": str(uuid4())},
        json={"name": name, "model_id": "demo-grok", "color": "lime"},
    )
    assert response.status_code == 202, response.text
    await drain_jobs()
    agent = UUID(response.json()["agent_id"])
    await client.post(f"{BASE}/{agent}/computer/start")
    return agent


async def take(client, agent) -> None:
    assert (await client.post(f"{BASE}/{agent}/computer/control")).status_code == 200


async def new_handoff(client, agent) -> UUID:
    response = await client.post("/api/handoffs", json={"agent_id": str(agent), "title": "Tidy", "brief": "Do it"})
    assert response.status_code == 201, response.text
    return UUID(response.json()["id"])


async def handoff(client, handoff_id) -> dict:
    return (await client.get(f"/api/handoffs/{handoff_id}")).json()


async def test_handoff_waits_while_a_person_has_control_then_starts_on_hand_back(
    client, db, tenant, drain_jobs, starts
):
    agent = await make_agent(client, drain_jobs)
    await take(client, agent)
    held = await new_handoff(client, agent)
    await drain_jobs()

    row = await handoff(client, held)
    assert row["state"] == "queued" and row["status_note"].startswith(HELD), row
    assert starts == []
    assert await db.fetchval("SELECT count(*) FROM managed_agent_runs WHERE tenant_id=$1", tenant) == 0
    await dispatch.sweep()  # the sweep keeps waiting, and does not start it either
    await drain_jobs()
    assert (await handoff(client, held))["state"] == "queued" and starts == []

    assert (await client.delete(f"{BASE}/{agent}/computer/control")).status_code == 200
    await drain_jobs()  # hand back kicks the queue
    row = await handoff(client, held)
    assert row["state"] == "done" and row["status_note"] is None, row
    assert len(starts) == 1


async def test_stopped_screen_releases_queued_work(client, drain_jobs, starts, monkeypatch):
    from demarly.features.agent_computer.provider import FakeComputerProvider, ProviderError

    agent = await make_agent(client, drain_jobs)
    await take(client, agent)
    held = await new_handoff(client, agent)
    await drain_jobs()
    assert (await handoff(client, held))["state"] == "queued" and not starts

    async def stopped(self, sandbox_id):
        raise ProviderError("desktop_not_running", "The desktop stopped.")

    monkeypatch.setattr(FakeComputerProvider, "screenshot", stopped)
    assert (await client.get(f"{BASE}/{agent}/computer/screenshot")).status_code == 409
    # A confirmed stop wakes the queue without waiting for the periodic sweep.
    await drain_jobs()
    assert (await handoff(client, held))["state"] == "done" and len(starts) == 1


async def test_handoff_starts_after_the_control_lease_expires(client, db, tenant, drain_jobs, starts):
    agent = await make_agent(client, drain_jobs)
    await take(client, agent)
    held = await new_handoff(client, agent)
    await drain_jobs()
    assert (await handoff(client, held))["state"] == "queued" and starts == []

    await db.execute(
        "UPDATE agent_computers SET control_expires_at = now() - interval '1 second' WHERE tenant_id=$1", tenant
    )
    await dispatch.sweep()  # nobody hands back: the recurring sweep notices the lapse
    await drain_jobs()
    assert (await handoff(client, held))["state"] == "done" and len(starts) == 1


async def test_take_control_and_claim_serialize_on_the_computer_row(client, db, tenant, drain_jobs, starts, principal):
    agent = await make_agent(client, drain_jobs)
    queued = await new_handoff(client, agent)

    # Interleaving 1: the claim holds the computer lock mid-flight. take_control must wait for it
    # and then see the reserved run, so it is refused rather than slipping in before the run starts.
    entered, release = asyncio.Event(), asyncio.Event()
    real_lock = computer.lock_user_control

    async def slow_lock(t, a):
        held = await real_lock(t, a)
        entered.set()
        await release.wait()
        return held

    computer.lock_user_control = slow_lock
    try:
        job = asyncio.create_task(dispatch.run_dispatch(tenant, queued))
        await entered.wait()
        taking = asyncio.create_task(computer.take_control(principal, agent))
        await asyncio.sleep(0.3)
        assert not taking.done(), "take_control must wait for the dispatch claim's lock"
        release.set()
        await job
        with pytest.raises(Conflict) as refused:
            await taking
        assert refused.value.code == "computer_agent_working"
    finally:
        computer.lock_user_control = real_lock
    await drain_jobs()
    assert (await handoff(client, queued))["state"] == "done" and len(starts) == 1

    # Interleaving 2: control is taken first. The claim then finds the lease and reserves nothing.
    await take(client, agent)
    later = await new_handoff(client, agent)
    await dispatch.run_dispatch(tenant, later)
    assert await db.fetchval("SELECT count(*) FROM managed_agent_runs WHERE tenant_id=$1", tenant) == 1
    assert (await handoff(client, later))["status_note"].startswith(HELD)


async def test_take_control_refused_while_a_run_is_reserved_but_not_working(client, db, tenant, drain_jobs, starts):
    agent = await make_agent(client, drain_jobs)
    queued = await new_handoff(client, agent)
    await dispatch.run_dispatch(tenant, queued)  # reserved; its job has not run yet
    assert await db.fetchval("SELECT status FROM agents WHERE id=$1", agent) != "working"
    refused = await client.post(f"{BASE}/{agent}/computer/control")
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "computer_agent_working"
    await drain_jobs()
    assert (await handoff(client, queued))["state"] == "done"


async def test_routine_run_now_waits_during_control_then_runs(client, db, tenant, drain_jobs, starts):
    agent = await make_agent(client, drain_jobs)
    routine = (
        await client.post(
            f"/api/agents/{agent}/routines",
            json={"name": "Brief", "instructions": "Summarise.", "schedule": {"kind": "daily", "time": "09:00"}},
        )
    ).json()
    await take(client, agent)

    assert (await client.post(f"/api/routines/{routine['id']}/run")).status_code == 202
    await drain_jobs()
    run = (await client.get(f"/api/routines/{routine['id']}/runs")).json()[0]
    assert run["status"] == "queued" and run["handoff_id"] and not run["error"], run  # waiting, not failed
    assert starts == []
    again = await client.post(f"/api/routines/{routine['id']}/run")
    assert again.status_code == 409 and again.json()["error"]["code"] == "routine_running"
    await routines.refresh_runs(tenant)
    assert await db.fetchval("SELECT count(*) FROM handoffs WHERE tenant_id=$1", tenant) == 1  # no double dispatch
    assert (await handoff(client, run["handoff_id"]))["status_note"].startswith(HELD)

    await client.delete(f"{BASE}/{agent}/computer/control")
    await drain_jobs()
    runs = (await client.get(f"/api/routines/{routine['id']}/runs")).json()
    assert len(runs) == 1 and runs[0]["status"] == "done" and len(starts) == 1


async def test_another_tenants_lease_does_not_block_this_tenant(client, db, tenant, other_tenant, drain_jobs, starts):
    agent = await make_agent(client, drain_jobs)
    await take(client, agent)
    # The lease belongs to `tenant`; the same agent id under another tenant is not held,
    # and asking never creates or locks a row for it.
    assert await computer.user_holds_control(tenant, agent) is True
    assert await computer.user_holds_control(other_tenant, agent) is False
    assert await computer.lock_user_control(other_tenant, agent) is False
    assert await db.fetchval("SELECT count(*) FROM agent_computers WHERE tenant_id=$1", other_tenant) == 0

    await client.delete(f"{BASE}/{agent}/computer/control")
    free = await make_agent(client, drain_jobs, name="Writer")
    await take(client, agent)  # agent A is held; agent B of the same tenant is not
    handed = await new_handoff(client, free)
    await drain_jobs()
    assert (await handoff(client, handed))["state"] == "done" and len(starts) == 1
