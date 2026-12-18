"""Explicitly authorized test of one real Boat VM through the local API and Postgres."""

from __future__ import annotations

import asyncio
import os
from dataclasses import replace
from uuid import UUID, uuid4

import pytest

from demarly.features.managed_agents.boat import BoatProvider
from demarly.features.managed_agents.provider import ProviderError, get_provider, sanitize_detail

pytestmark = pytest.mark.skipif(
    os.environ.get("DEMARLY_BOAT_LIVE") != "1" or not os.environ.get("DEMARLY_BOAT_API_KEY"),
    reason="live Boat gate requires explicit authorization and a paid scoped test account",
)


async def _await_provider(provider: BoatProvider, sandbox: str, target: str, seconds: float) -> None:
    deadline = asyncio.get_running_loop().time() + seconds
    while asyncio.get_running_loop().time() < deadline:
        if await provider.status(sandbox) == target:
            return
        await asyncio.sleep(3)
    raise AssertionError(f"The pilot sandbox did not reach {target}.")


async def _assert_inference(client, db, tenant, drain_jobs, agent_id, thread_id, model, marker) -> None:
    handoff = await client.post(
        "/api/handoffs",
        json={
            "agent_id": str(agent_id),
            "thread_id": thread_id,
            "title": "Pilot check",
            "brief": f"Return exactly {marker} in your final answer.",
        },
    )
    assert handoff.status_code == 201, handoff.text
    handoff_id = UUID(handoff.json()["id"])
    deadline = asyncio.get_running_loop().time() + 100
    result = handoff.json()
    while asyncio.get_running_loop().time() < deadline:
        await drain_jobs(timeout=60, wait_scheduled=False)
        result = (await client.get(f"/api/handoffs/{handoff_id}")).json()
        if result["state"] in {"done", "failed", "expired", "cancelled"}:
            break
        await asyncio.sleep(2)
    assert result["state"] == "done", result.get("error")
    assert marker in result["result"]["summary"]
    assert (
        await db.fetchval(
            "SELECT model_id FROM managed_agent_runs WHERE tenant_id=$1 AND handoff_id=$2", tenant, handoff_id
        )
        == model
    )
    print(f"Pi completed a real OpenRouter inference turn with {model}.", flush=True)


async def test_live_create_prepare_run_delete(client, db, tenant, drain_jobs, monkeypatch) -> None:
    provider = get_provider(tenant)
    assert isinstance(provider, BoatProvider), "Provide Boat, OpenRouter and a pinned guest release in live mode."
    trial_ttl = os.environ.get("DEMARLY_BOAT_TEST_TTL_SECONDS")
    if trial_ttl:
        monkeypatch.setattr(provider.client, "config", replace(provider.config, ttl_seconds=int(trial_ttl)))
        provider = get_provider(tenant)
        assert isinstance(provider, BoatProvider)
        print(f"Using a trial-only auto-stop test sandbox ({trial_ttl} seconds).", flush=True)
    options = (await client.get("/api/managed-agents/options")).json()
    assert options["enabled"] and options["provider"] == "boat" and options["models"]
    model = options["models"][0]["id"]
    next_model = os.environ.get("DEMARLY_BOAT_TEST_OTHER_MODEL")
    if next_model:
        assert next_model != model and next_model in {entry["id"] for entry in options["models"]}
    key = str(uuid4())
    route = "/api/managed-agents"
    body = {"name": f"Boat pilot {key[:8]}", "model_id": model, "color": "lime"}
    created = await client.post(route, headers={"Idempotency-Key": key}, json=body)
    assert created.status_code == 202, created.text
    agent_id = UUID(created.json()["agent_id"])
    sandbox = None
    try:
        replay = await client.post(route, headers={"Idempotency-Key": key}, json=body)
        assert replay.json() == created.json()
        await db.execute(
            "UPDATE jobs SET max_attempts=2 WHERE tenant_id=$1 AND kind='managed_agents.lifecycle' AND dedupe_key=$2",
            tenant,
            created.json()["operation_id"],
        )
        await drain_jobs(timeout=420, wait_scheduled=True)
        binding = await db.fetchrow(
            "SELECT sandbox_id,state,error_code FROM managed_agents WHERE tenant_id=$1 AND agent_id=$2",
            tenant,
            agent_id,
        )
        sandbox = binding["sandbox_id"]
        if binding["error_code"] in {"install_failed", "runtime_version_mismatch"} and sandbox:
            try:
                health_probe = await provider.command(sandbox, "health", {})
                print(
                    "Guest readiness:",
                    {
                        key: health_probe.get(key)
                        for key in ("ready", "protocol", "runtime_version", "engine", "reason")
                    },
                    "binding matches:",
                    health_probe.get("agent_id") == str(agent_id),
                    flush=True,
                )
            except ProviderError as exc:
                print("Guest readiness unavailable:", exc.code, flush=True)
            try:
                diagnosis = await provider.client.run_command(
                    sandbox,
                    command="systemctl show demarly-agent -p ActiveState -p SubState -p ExecMainStatus; "
                    "grep -E '^DEMARLY_AGENT_(ENGINE|MODELS)=' /etc/demarly-agent/agent.env; "
                    "if grep -q '^OPENROUTER_API_KEY=' /etc/demarly-agent/agent.env; then echo model-key-set; fi; "
                    "journalctl -u demarly-agent --no-pager -n 10 -o cat",
                    stdin="",
                    timeout=20,
                    user="root",
                )
                print(sanitize_detail(diagnosis.get("stdout", ""), limit=1400), flush=True)
            except ProviderError as exc:
                print("Guest diagnostic unavailable:", exc.code, flush=True)
        assert binding["state"] == "ready", binding["error_code"]
        health = await provider.command(sandbox, "health", {})
        assert health["ready"] and health["engine"] == "pi" and health["agent_id"] == str(agent_id)
        print(f"Boat VM private and ready with bound Pi runtime. Selected model {model}.", flush=True)

        thread = (await client.post("/api/desk/threads", json={"title": "Isolated Boat inference pilot"})).json()
        await _assert_inference(client, db, tenant, drain_jobs, agent_id, thread["id"], model, "DEMARLY_PI_BOAT_OK")
        if next_model:
            updated = await client.patch(f"{route}/{agent_id}", json={"model_id": next_model})
            assert updated.is_success and updated.json()["managed"]["model_id"] == next_model
            await _assert_inference(
                client, db, tenant, drain_jobs, agent_id, thread["id"], next_model, "DEMARLY_PI_SWITCH_OK"
            )
    finally:
        binding = await db.fetchrow(
            "SELECT sandbox_id,state,boat_create_requested_at FROM managed_agents WHERE tenant_id=$1 AND agent_id=$2",
            tenant,
            agent_id,
        )
        if binding is not None:
            sandbox = binding["sandbox_id"] or sandbox
        if binding is not None and binding["state"] in {"ready", "failed", "stopped"}:
            deleting = await client.delete(f"{route}/{agent_id}")
            if deleting.status_code == 202:
                await drain_jobs(timeout=240, wait_scheduled=True)
                op = (await client.get(f"{route}/operations/{deleting.json()['operation_id']}")).json()
                if op["state"] == "done":
                    if binding["sandbox_id"]:
                        assert await provider.status(binding["sandbox_id"]) == "missing"
                        print("Boat confirmed pilot VM deletion.", flush=True)
                    sandbox = None
                else:
                    sandbox = binding["sandbox_id"]
            else:
                sandbox = binding["sandbox_id"]
        if sandbox is not None:
            await provider.delete(sandbox)
            await _await_provider(provider, sandbox, "missing", 300)
            print("Boat confirmed pilot VM deletion through the cleanup path.", flush=True)
