"""Stopping a handoff over REST, with the real runs_http adapter and a fake Hermes gateway."""

from __future__ import annotations

import asyncio
from uuid import UUID

import httpx
import pytest

from demarly import jobs
from demarly import secrets as secret_store
from demarly.adapters import runs_http
from demarly.adapters.base import StopResult
from demarly.features.handoffs import dispatch, service
from tests.adapters import runs_http_fake as fake
from tests.handoffs.support import events_of, make_agent, row_of

UNKNOWN = "Hermes could not confirm the execution outcome. Resolve the unknown run in Hermes before retrying."
CONFIRMED = "The agent confirmed that the run was cancelled."


@pytest.fixture
async def gateway(monkeypatch):
    monkeypatch.setattr(fake, "TERMINAL", fake.TERMINAL | {"execution_unknown", "timed_out", "interrupted"})
    server = fake.Gateway()
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


async def _handoff(client, tenant, link, gateway) -> dict:
    agent = await make_agent(
        tenant, name="Runner", link=link, adapter_type="runs_http", adapter_config={"base_url": gateway.base_url}
    )
    await secret_store.put_secret(tenant, f"agent/{agent['id']}/api_key", gateway.key)
    created = await client.post("/api/handoffs", json={"agent_id": str(agent["id"]), "title": "Review", "brief": "x"})
    assert created.status_code == 201, created.text
    handoff = created.json()
    return {**handoff, "id": UUID(handoff["id"])}


async def _cancel(client, handoff) -> dict:
    response = await client.post(f"/api/handoffs/{handoff['public_id']}/cancel")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize(
    ("status", "state", "note"),
    [
        ("interrupted", "stop_requested", "Hermes reported that the run was interrupted."),
        ("failed", "stop_requested", "The run failed, so the stop did not cancel it."),
        ("unknown", "stop_requested", UNKNOWN),
        ("execution_unknown", "stop_requested", UNKNOWN),
        ("timed_out", "stop_requested", "Hermes reported that the run timed out."),
        ("completed", "stop_requested", "The run completed, so the stop did not cancel it."),
        ("cancelled", "cancelled", CONFIRMED),
    ],
)
async def test_stopping_a_handoff_whose_run_already_ended(client, tenant, link, gateway, status, state, note):
    handoff = await _handoff(client, tenant, link, gateway)
    run = fake.Run(session_id=None, task="")
    run.finish(status)
    gateway.runs[run.id] = run
    # The dispatch that sent this run is gone, for example after a restart. Only the row knows the run.
    await service.transition(tenant, handoff["id"], "sent", fields={"remote_id": run.id})

    stopped = await _cancel(client, handoff)
    assert (stopped["state"], stopped["status_note"]) == (state, note)
    assert not gateway.stops and not gateway.creates
    if state == "stop_requested":
        assert (await events_of(tenant, handoff["id"]))[-1]["data"] == {"text": note, "stop_confirmed": False}


@pytest.mark.parametrize(
    ("final", "state"),
    [
        ("cancelled", "cancelled"),
        ("unknown", "stop_requested"),
        ("completed", "stop_requested"),
        ("interrupted", "stop_requested"),
    ],
)
async def test_stopping_a_live_run_reports_how_it_ended(client, tenant, link, gateway, monkeypatch, final, state):
    working = asyncio.Event()

    async def execute(run):
        run.emit("message.delta", delta="Working")
        working.set()
        await run.stop_requested.wait()
        await asyncio.sleep(0.2)
        run.finish(final)

    monkeypatch.setattr(fake, "_execute", execute)
    handoff = await _handoff(client, tenant, link, gateway)
    dispatching = asyncio.create_task(jobs.drain())
    async with asyncio.timeout(15):
        await working.wait()
        while (await row_of(tenant, handoff["id"]))["remote_id"] is None:
            await asyncio.sleep(0.02)
        await _cancel(client, handoff)
        await dispatching
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == state
    assert gateway.stops == [row["remote_id"]] and len(gateway.creates) == 1
    unconfirmed = [event for event in await events_of(tenant, handoff["id"]) if "stop_confirmed" in event["data"]]
    assert bool(unconfirmed) is (state == "stop_requested")


async def test_direct_stop_holds_the_slot_only_until_a_terminal_response(client, tenant, link, gateway):
    first = await _handoff(client, tenant, link, gateway)
    run = fake.Run(session_id=None, task="")
    gateway.runs[run.id] = run
    row = await service.transition(tenant, first["id"], "sent", fields={"remote_id": run.id})
    agent = await dispatch.load_agent(tenant, row["agent_id"])
    adapter = dispatch.get_adapter("runs_http")
    second = await service.create_handoff(tenant, agent_id=row["agent_id"], title="Next", brief="y")

    async with asyncio.timeout(10):
        stopping = asyncio.create_task(_cancel(client, first))
        await run.stop_requested.wait()
        assert await dispatch.claim(tenant, agent, link, adapter) is None
        run.finish("unknown")
        stopped = await stopping
    assert (stopped["state"], stopped["status_note"]) == ("stop_requested", UNKNOWN)
    assert (await dispatch.claim(tenant, agent, link, adapter))["id"] == second["id"]
    assert gateway.stops == [run.id] and not gateway.creates
    row = await row_of(tenant, first["id"])
    await service.sweep_leases(row["lease_expires_at"])
    closed = await row_of(tenant, first["id"])
    assert (closed["state"], closed["status_note"]) == ("cancelled", UNKNOWN)


@pytest.mark.parametrize("response", ["transient", "persistent", "unknown_execution", "stopping"])
async def test_dispatch_retries_only_a_failed_endpoint_stop_once(client, tenant, link, gateway, monkeypatch, response):
    monkeypatch.setattr(runs_http, "STOP_WAIT_SECONDS", 0.5)
    if response == "unknown_execution":
        gateway.stop_refusal = response
    attempts = []
    post = httpx.AsyncClient.post

    async def stop_request(self, url, **kwargs):
        if url.endswith("/stop"):
            attempts.append(url)
            if response == "persistent" or (response == "transient" and len(attempts) == 1):
                return httpx.Response(503)
        return await post(self, url, **kwargs)

    async def execute(run):
        await run.stop_requested.wait()
        if response != "stopping":
            run.finish("cancelled")

    monkeypatch.setattr(httpx.AsyncClient, "post", stop_request)
    monkeypatch.setattr(fake, "_execute", execute)
    handoff = await _handoff(client, tenant, link, gateway)
    async with asyncio.timeout(10):
        dispatching = asyncio.create_task(jobs.drain())
        while (await row_of(tenant, handoff["id"]))["remote_id"] is None:
            await asyncio.sleep(0.02)
        assert (await _cancel(client, handoff))["state"] == "stop_requested"
        await dispatching
    row = await row_of(tenant, handoff["id"])
    assert len(gateway.creates) == 1
    assert len(attempts) == (2 if response in {"transient", "persistent"} else 1)
    if response == "transient":
        assert row["state"] == "cancelled" and gateway.runs[row["remote_id"]].status == "cancelled"
    else:
        assert row["state"] == "stop_requested"
        assert row["error"] == (UNKNOWN if response == "unknown_execution" else None)


async def _claim_first(client, tenant, link, gateway):
    first = await _handoff(client, tenant, link, gateway)
    agent = await dispatch.load_agent(tenant, (await row_of(tenant, first["id"]))["agent_id"])
    adapter = dispatch.get_adapter("runs_http")
    claimed = await dispatch.claim(tenant, agent, link, adapter)
    second = await service.create_handoff(tenant, agent_id=agent["id"], title="Next", brief="y")
    return first, second, claimed, agent, adapter


@pytest.mark.parametrize(
    ("submission", "withdrawn"),
    [
        ("before", True), ("connect", True), (401, True), (422, True),
        ("read", False), (408, False), (503, False), (202, False),
    ],
)
async def test_stop_during_submission_releases_only_known_unsent_work(
    client, tenant, link, gateway, monkeypatch, submission, withdrawn
):
    first, second, claimed, agent, adapter = await _claim_first(client, tenant, link, gateway)
    attempts = []

    async def submit(request):
        attempts.append(request.url.path)
        await _cancel(client, first)
        if submission == "connect":
            raise httpx.ConnectTimeout("no connection")
        if submission == "read":
            raise httpx.ReadTimeout("no reply")
        return httpx.Response(submission, json={})

    if submission == "before":
        await _cancel(client, first)
    monkeypatch.setattr(runs_http, "safe_client", lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(submit)))
    assert await dispatch.run_adapter(tenant, claimed, agent, link, adapter)
    assert attempts == ([] if submission == "before" else ["/v1/runs"])
    row = await row_of(tenant, first["id"])
    assert row["error"] is None and row["remote_id"] is None
    next_claim = await dispatch.claim(tenant, agent, link, adapter)
    if withdrawn:
        assert row["state"] == "cancelled"
        assert next_claim["id"] == second["id"]
    else:
        assert row["state"] == "stop_requested"
        assert next_claim is None


async def test_stop_before_the_run_id_arrives_still_reaches_the_agent(client, tenant, link, gateway, monkeypatch):
    first, second, claimed, agent, adapter = await _claim_first(client, tenant, link, gateway)
    created = adapter._created

    async def stop_before_id(response, key):
        await _cancel(client, first)
        return await created(response, key)

    async def execute(run):
        await run.stop_requested.wait()
        run.finish("cancelled")

    monkeypatch.setattr(fake, "_execute", execute)
    monkeypatch.setattr(adapter, "_created", stop_before_id)
    async with asyncio.timeout(10):
        assert await dispatch.run_adapter(tenant, claimed, agent, link, adapter)
    row = await row_of(tenant, first["id"])
    assert row["state"] == "cancelled" and gateway.stops == [row["remote_id"]]
    assert (await dispatch.claim(tenant, agent, link, adapter))["id"] == second["id"]


@pytest.mark.parametrize(("status", "reason"), [("completed", "completed"), ("failed", "failed"), ("unknown", UNKNOWN)])
async def test_terminal_result_racing_a_stop_releases_the_slot(
    client, tenant, link, gateway, monkeypatch, status, reason
):
    first, second, claimed, agent, adapter = await _claim_first(client, tenant, link, gateway)

    async def execute(run):
        run.finish(status)

    async def unavailable(*args):
        return StopResult(False)

    apply_result = dispatch._apply_result

    async def stop_before_result(*args):
        await _cancel(client, first)
        return await apply_result(*args)

    monkeypatch.setattr(fake, "_execute", execute)
    monkeypatch.setattr(dispatch, "stop_remote", unavailable)
    monkeypatch.setattr(dispatch, "_apply_result", stop_before_result)
    assert await dispatch.run_adapter(tenant, claimed, agent, link, adapter)
    row = await row_of(tenant, first["id"])
    assert row["state"] == "stop_requested"
    assert row["error"] and reason in row["error"]
    assert row["status_note"] == row["error"]
    assert (await dispatch.claim(tenant, agent, link, adapter))["id"] == second["id"]
