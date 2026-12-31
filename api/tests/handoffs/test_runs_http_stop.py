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


async def _check_now(db, tenant):
    # Advance just the durable check. A fresh worker has no dispatch task or adapter state.
    (job,) = await db.fetch(
        "UPDATE jobs SET run_at = now() WHERE tenant_id = $1 AND kind = $2 AND status = 'queued' RETURNING id",
        tenant,
        dispatch.STOP_CHECK_JOB,
    )
    await jobs.JobWorker(run_recurring=False).run_once()
    return await jobs.get_job(tenant, job["id"])


@pytest.mark.parametrize(
    ("final", "late_id", "error"),
    [
        ("cancelled", False, None),
        ("cancelled", True, None),
        ("completed", False, "The run completed, so the stop did not cancel it."),
    ],
)
async def test_slow_stop_releases_slot_after_both_waits_end(
    client, db, tenant, link, gateway, monkeypatch, final, late_id, error
):
    monkeypatch.setattr(runs_http, "STOP_WAIT_SECONDS", 0.1)
    first, second, claimed, agent, adapter = await _claim_first(client, tenant, link, gateway)
    created = adapter._created

    async def stop_before_id(response, key):
        await _cancel(client, first)
        return await created(response, key)

    async def execute(run):
        await run.stop_requested.wait()  # Stay in stopping until both foreground observers have left.

    if late_id:
        monkeypatch.setattr(adapter, "_created", stop_before_id)
    monkeypatch.setattr(fake, "_execute", execute)
    async with asyncio.timeout(5):
        sending = asyncio.create_task(dispatch.run_adapter(tenant, claimed, agent, link, adapter))
        if not late_id:
            while (await row_of(tenant, first["id"]))["remote_id"] is None:
                await asyncio.sleep(0.02)
            assert (await _cancel(client, first))["state"] == "stop_requested"
        await sending
    await jobs.drain()
    assert await dispatch.claim(tenant, agent, link, adapter) is None
    before = await row_of(tenant, first["id"])
    run = gateway.runs[before["remote_id"]]
    reads = gateway.status_reads
    pending = await _check_now(db, tenant)
    assert pending["status"] == "queued" and pending["run_at"] > service.utcnow()
    assert gateway.status_reads == reads + 1
    assert (await row_of(tenant, first["id"]))["lease_expires_at"] == before["lease_expires_at"]

    run.finish(final)
    checked = await _check_now(db, tenant)
    assert checked["id"] == pending["id"] and checked["status"] == "done"
    assert gateway.status_reads == reads + 2 and gateway.stops == [run.id] and len(gateway.creates) == 1
    row = await row_of(tenant, first["id"])
    assert row["state"] == ("stop_requested" if error else "cancelled")
    assert row["error"] == error and row["status_note"] == (error or CONFIRMED)
    assert (await dispatch.claim(tenant, agent, link, adapter))["id"] == second["id"]


@pytest.mark.parametrize("change", ["deadline", "gateway", "wrong_run", "replaced", "settled"])
async def test_stop_check_ignores_stale_results(client, db, tenant, other_tenant, link, gateway, monkeypatch, change):
    monkeypatch.setattr(runs_http, "STOP_WAIT_SECONDS", 0.05)
    first = await _handoff(client, tenant, link, gateway)
    run = fake.Run(session_id=None, task="")
    gateway.runs[run.id] = run
    row = await service.transition(tenant, first["id"], "sent", fields={"remote_id": run.id})
    await _cancel(client, first)
    await jobs.drain()
    reads = gateway.status_reads
    run.finish("cancelled")
    job = await db.fetchrow("SELECT * FROM jobs WHERE tenant_id = $1 AND kind = $2", tenant, dispatch.STOP_CHECK_JOB)
    assert await dispatch.check_http_stop(other_tenant, first["id"], job["payload"]["scope"])
    assert gateway.status_reads == reads
    if change == "deadline":
        await db.execute(
            "UPDATE handoffs SET lease_expires_at = now() WHERE tenant_id = $1 AND id = $2", tenant, first["id"]
        )
    elif change == "gateway":
        await db.execute(
            "UPDATE agents SET adapter_config = $3 WHERE tenant_id = $1 AND id = $2",
            tenant,
            row["agent_id"],
            {"base_url": gateway.base_url + "/other"},
        )
    elif change == "wrong_run":
        run.final["run_id"] = "another-run"
    else:
        get = httpx.AsyncClient.get

        async def race(self, url, **kwargs):
            response = await get(self, url, **kwargs)
            if change == "replaced":
                await db.execute(
                    "UPDATE handoffs SET remote_id = 'new' WHERE tenant_id = $1 AND id = $2", tenant, first["id"]
                )
            else:
                await service.record_unconfirmed_stop(tenant, first["id"], UNKNOWN, remote_ended=True)
            return response

        monkeypatch.setattr(httpx.AsyncClient, "get", race)
    checked = await _check_now(db, tenant)
    assert checked["status"] == ("queued" if change == "wrong_run" else "done")
    assert gateway.status_reads == reads + (0 if change in {"deadline", "gateway"} else 1)
    assert gateway.stops == [run.id] and not gateway.creates
    after = await row_of(tenant, first["id"])
    assert after["state"] == "stop_requested"
    assert after["error"] == (UNKNOWN if change == "settled" else None)


async def test_stop_check_survives_interrupted_cancel_request(client, db, tenant, link, gateway):
    first = await _handoff(client, tenant, link, gateway)
    run = fake.Run(session_id=None, task="")
    gateway.runs[run.id] = run
    await service.transition(tenant, first["id"], "sent", fields={"remote_id": run.id})

    async with asyncio.timeout(5):
        stopping = asyncio.create_task(_cancel(client, first))
        await run.stop_requested.wait()
        stopping.cancel()
        with pytest.raises(asyncio.CancelledError):
            await stopping
    run.finish("cancelled")
    await _check_now(db, tenant)
    assert (await row_of(tenant, first["id"]))["status_note"] == CONFIRMED
    assert gateway.stops == [run.id] and not gateway.creates
