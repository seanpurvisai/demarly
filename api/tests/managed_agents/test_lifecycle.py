import asyncio
from dataclasses import replace
from uuid import UUID

import pytest

from demarly.errors import NotFound
from demarly.features.managed_agents import service
from demarly.features.managed_agents.openrouter_catalog import UNAVAILABLE_CATALOGUE, ModelCatalogue
from demarly.features.managed_agents.schemas import Patch

BASE = "/api/managed-agents"
BODY = {"name": "Research", "model_id": "demo-grok", "color": "lime"}


async def test_lifecycle(client, db, tenant, other_tenant, principal, monkeypatch, drain_jobs):
    monkeypatch.delenv("DEMARLY_MANAGED_AGENTS_PROVIDER", raising=False)
    assert not (await client.get(BASE + "/options")).json()["enabled"]
    headers = {"Idempotency-Key": "create-research"}
    assert (await client.post(BASE, headers=headers, json=BODY)).status_code == 503
    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    options = (await client.get(BASE + "/options")).json()
    assert options["enabled"] and options["provider"] == "fake"
    first, second = await asyncio.gather(*(client.post(BASE, headers=headers, json=BODY) for _ in range(2)))
    assert first.status_code == second.status_code == 202, first.text
    assert first.json() == second.json()
    ids = first.json()
    agent, op = UUID(ids["agent_id"]), UUID(ids["operation_id"])
    path = f"{BASE}/{agent}"
    generic = f"/api/agents/{agent}"
    assert (await client.get(generic)).json()["managed"]["state"] == "provisioning"
    assert (await client.post(BASE, headers=headers, json={**BODY, "color": "cyan"})).status_code == 409
    foreign = replace(principal, tenant_id=other_tenant)
    with pytest.raises(NotFound):
        await service.operation(other_tenant, op)
    with pytest.raises(NotFound):
        await service.patch(foreign, agent, Patch(color="cyan"))
    with pytest.raises(NotFound):
        await service.action(foreign, agent, "stop")
    await drain_jobs()
    assert (await client.get(BASE + f"/operations/{op}")).json()["state"] == "done"
    detail = (await client.get(generic)).json()
    assert detail["status"] == detail["managed"]["state"] == "ready"
    assert detail["adapter_type"] == "boat_managed"
    entity_type = await db.fetchval(
        "SELECT entity_type FROM activity_log WHERE tenant_id=$1 AND entity_id=$2 AND action='managed_agent.create'",
        tenant,
        str(agent),
    )
    assert entity_type == "agent"
    for route in ["test", "pause", "resume"]:
        assert (await client.post(generic + "/" + route)).status_code == 409
    assert (await client.patch(generic, json={"adapter_type": "mailbox"})).status_code == 409
    assert (await client.delete(generic)).status_code == 409
    assert (
        await client.post("/api/agents", json={"name": "Native", "adapter_type": "boat_managed"})
    ).status_code == 409
    for _ in range(2):
        result = await client.patch(path, json={"model_id": "demo-claude", "color": "cyan"})
        assert result.json()["managed"]["color"] == "cyan"
    assert (
        await db.fetchval(
            "SELECT config_revision FROM managed_agents WHERE tenant_id=$1 AND agent_id=$2", tenant, agent
        )
        == 2
    )
    for action, state in [("stop", "stopped"), ("start", "ready"), ("restart", "ready")]:
        response = await client.post(path + "/" + action)
        assert response.status_code == 202, response.text
        await drain_jobs()
        assert (await client.get(generic)).json()["managed"]["state"] == state
    assert (await client.delete(path)).status_code == 202
    await drain_jobs()
    assert (await client.get(generic)).status_code == 404
    assert str(agent) not in {a["id"] for a in (await client.get("/api/agents")).json()}
    assert (
        await db.fetchval(
            "SELECT name FROM agents WHERE tenant_id=$1 AND id=$2 AND archived_at IS NOT NULL", tenant, agent
        )
        == BODY["name"]
    )
    assert (await client.post(BASE, headers={"Idempotency-Key": "new-agent"}, json=BODY)).status_code == 202


async def test_lost_receipt_retry_and_health(client, db, tenant, monkeypatch, drain_jobs):
    from demarly.features.managed_agents import jobs
    from demarly.features.managed_agents.provider import FakeProvider, ProviderError, get_provider

    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    create_vm = FakeProvider.create
    allocated = []

    async def lose_receipt(self, **kwargs):
        allocated.append(await create_vm(self, **kwargs))
        if len(allocated) == 1:
            raise ProviderError("lost_receipt", retryable=True, ambiguous=True)
        return allocated[-1]

    monkeypatch.setattr(FakeProvider, "create", lose_receipt)
    result = (await client.post(BASE, headers={"Idempotency-Key": "lost"}, json=BODY)).json()
    agent, op = UUID(result["agent_id"]), result["operation_id"]
    await db.execute(
        "UPDATE jobs SET max_attempts=1 WHERE tenant_id=$1 AND kind=$2 AND dedupe_key=$3", tenant, jobs.KIND, op
    )
    await drain_jobs()
    failed = (await client.get(BASE + "/operations/" + op)).json()
    assert failed["state"] == "failed" and failed["retryable"]
    assert (await client.post(f"{BASE}/{agent}/retry")).status_code == 202
    await drain_jobs()
    assert len(allocated) == 2 and allocated[0] == allocated[1]
    assert (await client.get(f"/api/agents/{agent}")).json()["status"] == "ready"
    await get_provider().stop(allocated[0])
    await jobs.check_ready_agents()
    detail = (await client.get(f"/api/agents/{agent}")).json()
    assert detail["status"] == "offline" and detail["managed"]["error_code"] == "sandbox_stopped"
    assert (await client.post(f"{BASE}/{agent}/retry")).status_code == 202
    await drain_jobs()
    assert (await client.get(f"/api/agents/{agent}")).json()["status"] == "ready"


async def test_runtime_identity_mismatch_does_not_make_agent_ready(client, monkeypatch, drain_jobs):
    from uuid import uuid4

    from demarly.features.managed_agents.provider import FakeProvider

    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    original = FakeProvider.command

    async def command(self, sandbox, name, payload):
        result = await original(self, sandbox, name, payload)
        if name == "health":
            return {**result, "agent_id": str(uuid4())}
        return result

    monkeypatch.setattr(FakeProvider, "command", command)
    response = await client.post(BASE, headers={"Idempotency-Key": "wrong-binding"}, json=BODY)
    assert response.status_code == 202
    await drain_jobs()
    agent = response.json()["agent_id"]
    detail = (await client.get(f"/api/agents/{agent}")).json()
    assert detail["status"] == "offline"
    assert detail["managed"]["error_code"] == "runtime_binding_mismatch"
    assert (await client.post("/api/handoffs", json={"agent_id": agent, "title": "Do work"})).status_code == 409


async def test_capacity_and_interlock(client, db, tenant, monkeypatch, drain_jobs):
    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    monkeypatch.setattr(service, "CAPACITY", 1)
    responses = await asyncio.gather(
        *(
            client.post(BASE, headers={"Idempotency-Key": f"capacity-{i}"}, json={**BODY, "name": f"Agent {i}"})
            for i in range(2)
        )
    )
    assert sorted(r.status_code for r in responses) == [202, 429]
    agent = UUID(next(r.json()["agent_id"] for r in responses if r.status_code == 202))
    await drain_jobs()
    handoff = await db.fetchval(
        """
        INSERT INTO handoffs(tenant_id,public_id,agent_id,title) VALUES ($1,'ho_interlock',$2,'Test') RETURNING id
    """,
        tenant,
        agent,
    )
    assert (await client.post(f"{BASE}/{agent}/stop")).status_code == 409
    await db.execute("UPDATE handoffs SET state='done' WHERE tenant_id=$1 AND id=$2", tenant, handoff)
    await db.execute(
        """
        INSERT INTO managed_agent_runs(tenant_id,agent_id,handoff_id,sandbox_id,model_id,
                                       config_revision,session_id,input)
        SELECT tenant_id,agent_id,$3,sandbox_id,model_id,config_revision,gen_random_uuid(),'prompt'
        FROM managed_agents WHERE tenant_id=$1 AND agent_id=$2
    """,
        tenant,
        agent,
        handoff,
    )
    assert (await client.delete(f"{BASE}/{agent}")).status_code == 409


async def test_provider_bound_catalogue(client, db, tenant, monkeypatch, drain_jobs):
    # These represent an operator-approved mock catalogue. The live provider is never invoked.
    selected = "fake"
    models = ("x-ai/grok-fixture", "anthropic/claude-fixture")
    catalogue_available = True

    async def account_models(_key):
        if not catalogue_available:
            return UNAVAILABLE_CATALOGUE
        return ModelCatalogue({model: f"OpenRouter {model}" for model in models})

    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    monkeypatch.setattr(service, "configured_provider_name", lambda: selected)
    monkeypatch.setattr(service, "openrouter_key", lambda: "fixture-inference-key")
    monkeypatch.setattr(service.openrouter_catalogue, "get", account_models)
    monkeypatch.setattr(service, "configured_boat_size", lambda: "small")
    demo = await client.post(BASE, headers={"Idempotency-Key": "demo"}, json=BODY)
    assert demo.status_code == 202
    original = demo.json()
    demo_id = original["agent_id"]
    await drain_jobs()
    selected = "boat"
    opts = (await client.get(BASE + "/options")).json()
    assert opts["enabled"] and opts["provider"] == "boat" and opts["estimate_monthly_usd"] == 13.14
    assert [choice["id"] for choice in opts["models"]] == list(models)
    assert (await client.get(f"/api/agents/{demo_id}")).json()["managed"]["model_id"] == "demo-grok"
    for method, suffix in [("POST", "/stop"), ("POST", "/retry"), ("DELETE", "")]:
        r = await client.request(method, BASE + "/" + demo_id + suffix)
        assert r.status_code == 409 and r.json()["error"]["code"] == "managed_provider_mismatch"
    assert (await client.patch(f"{BASE}/{demo_id}", json={"model_id": models[0]})).status_code == 409
    assert (await client.patch(f"{BASE}/{demo_id}", json={"color": "amber"})).status_code == 200
    replay = await client.post(BASE, headers={"Idempotency-Key": "demo"}, json=BODY)
    assert replay.json() == original
    invalid = await client.post(BASE, headers={"Idempotency-Key": "invalid"}, json=BODY)
    assert invalid.status_code == 400 and invalid.json()["error"]["code"] == "managed_model_unavailable"
    for model in ("grok\nsecret", "x" * 201, "a b"):
        assert (
            await client.post(BASE, headers={"Idempotency-Key": "shape"}, json={**BODY, "model_id": model})
        ).status_code == 422
    live = await client.post(
        BASE, headers={"Idempotency-Key": "boat"}, json={**BODY, "name": "Fixture", "model_id": models[0]}
    )
    assert live.status_code == 202, live.text
    agent = UUID(live.json()["agent_id"])
    assert (
        await db.fetchval("SELECT provider FROM managed_agents WHERE tenant_id=$1 AND agent_id=$2", tenant, agent)
        == "boat"
    )
    assert (await client.get(f"/api/agents/{agent}")).json()["managed"]["provider"] == "boat"
    patch = await client.patch(f"{BASE}/{agent}", json={"model_id": models[1]})
    assert patch.status_code == 200 and patch.json()["managed"]["model_id"] == models[1]
    models = (models[0],)
    assert (await client.patch(f"{BASE}/{agent}", json={"model_id": "unlisted"})).status_code == 400
    saved_model = "anthropic/claude-fixture"
    assert (await client.get(f"/api/agents/{agent}")).json()["managed"]["model_id"] == saved_model

    catalogue_available = False
    opts = (await client.get(BASE + "/options")).json()
    assert opts["provider"] == "boat" and not opts["enabled"] and opts["model_catalogue_unavailable"]
    assert (await client.patch(f"{BASE}/{agent}", json={"model_id": saved_model, "color": "amber"})).status_code == 200
    unavailable = await client.patch(f"{BASE}/{agent}", json={"model_id": models[0]})
    assert unavailable.status_code == 503
    assert unavailable.json()["error"]["code"] == "managed_model_catalogue_unavailable"

    replay = await client.post(
        BASE, headers={"Idempotency-Key": "boat"}, json={**BODY, "name": "Fixture", "model_id": models[0]}
    )
    assert replay.json() == live.json()
    selected = "fake"
    assert (await client.delete(f"{BASE}/{agent}")).status_code == 409
