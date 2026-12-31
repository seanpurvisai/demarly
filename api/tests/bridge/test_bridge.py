import asyncio
import json
from dataclasses import replace
from uuid import UUID, uuid4

import pytest

from demarly.auth import current_principal
from demarly.core import links
from demarly.features.bridge import jobs, runs, service
from demarly.features.bridge.schemas import MAX_FRAME, SCHEMA, Event, Hello


async def create(client, label="Workstation"):
    response = await client.post("/api/bridge/links", json={"label": label})
    assert response.status_code == 201
    return response.json()


async def exchange(client, code):
    response = await client.post("/api/bridge/enroll", json={"code": code})
    assert response.status_code == 200
    return response.json()


def hello(instance_id=None):
    return Hello.model_validate(
        {
            "schema": SCHEMA,
            "type": "hello",
            "instance_id": instance_id or uuid4(),
            "concurrency": 1,
            "harnesses": [{"kind": "claude", "version": "test 1.0"}],
        }
    )


def event(run_id, seq, kind, **data):
    return Event.model_validate(
        {
            "schema": SCHEMA,
            "type": "event",
            "run_id": run_id,
            "seq": seq,
            "event": kind,
            "data": data,
        }
    )


async def connect(client, label, handshake):
    created = await create(client, label)
    result = await exchange(client, created["code"])
    device = await service.authenticate(result["link_public_id"], result["credential"])
    assert device is not None
    await service.open_connection(device, handshake)
    return device


async def dispatch(client, db, device, handshake, drain_jobs, brief="Run local test"):
    (view,) = await service.list_links(device.tenant_id, device.link_id)
    agent = await client.get(f"/api/agents/{view['harnesses'][0]['agent_id']}")
    assert agent.json()["product"] == "claude_code"
    assert agent.json()["adapter_type"] == "bridge"
    handoff = await client.post(
        "/api/handoffs",
        json={
            "agent_id": agent.json()["id"],
            "title": "Bridge test",
            "brief": brief,
        },
    )
    assert handoff.status_code == 201
    await drain_jobs()
    async with db.transaction():
        await service.locked_device(device)
        (job,) = await runs.poll(device, handshake)
    assert job["type"] == "job"
    assert job["run_id"] == handoff.json()["id"]
    return job


async def apply(db, device, handshake, message):
    async with db.transaction():
        await service.locked_device(device)
        return await runs.handle_event(device, handshake.instance_id, message)


async def test_enrollment_is_atomic_and_revocable(client, db, tenant):
    created = await create(client)
    link_id = UUID(created["link"]["id"])
    row = await db.fetchrow("SELECT * FROM bridge_devices WHERE tenant_id = $1 AND link_id = $2", tenant, link_id)
    assert row["enrollment_hash"] == links.hash_token(created["code"])
    responses = await asyncio.gather(
        *[client.post("/api/bridge/enroll", json={"code": created["code"]}) for _ in range(2)]
    )
    assert sorted(r.status_code for r in responses) == [200, 401]
    result = next(r.json() for r in responses if r.status_code == 200)
    assert await service.authenticate(result["link_public_id"], result["credential"]) is not None
    assert await links.verify_token(result["link_public_id"], result["credential"]) is None
    assert (await client.delete(f"/api/bridge/links/{link_id}")).status_code == 204
    assert await service.authenticate(result["link_public_id"], result["credential"]) is None
    pending = await create(client)
    assert (await client.delete(f"/api/bridge/links/{pending['link']['id']}")).status_code == 204
    assert (await client.post("/api/bridge/enroll", json={"code": pending["code"]})).status_code == 401
    expired = await create(client)
    await db.execute(
        """
        UPDATE bridge_devices SET enrollment_expires_at = now() - interval '1 second'
        WHERE tenant_id = $1 AND link_id = $2
        """,
        tenant,
        UUID(expired["link"]["id"]),
    )
    assert (await client.post("/api/bridge/enroll", json={"code": expired["code"]})).status_code == 401


async def test_job_carries_the_whole_brief(client, db, drain_jobs):
    handshake = hello()
    device = await connect(client, "Long brief", handshake)
    brief = "\U0001f600" * 39_980 + " Final instruction."
    job = await dispatch(client, db, device, handshake, drain_jobs, brief)
    assert brief in job["job"]["input"]
    # The bridge closes the socket on a larger frame. JSON is sent as UTF-8, not ASCII escapes.
    assert len(json.dumps({"schema": SCHEMA, **job}, ensure_ascii=False).encode()) < MAX_FRAME


async def test_tenant_link_and_run_isolation(app, client, db, principal, other_tenant, drain_jobs):
    own_hello = hello()
    own = await connect(client, "Owner workstation", own_hello)
    job = await dispatch(client, db, own, own_hello, drain_jobs)
    app.dependency_overrides[current_principal] = lambda: replace(principal, tenant_id=other_tenant)
    try:
        assert (await client.get("/api/bridge/links")).json() == {"links": []}
        assert (await client.delete(f"/api/bridge/links/{own.link_id}")).status_code == 404
        assert (await client.get(f"/api/handoffs/{job['run_id']}")).status_code == 404
        foreign_hello = hello(own_hello.instance_id)
        created = await create(client, "Other workstation")
        enrolled = await exchange(client, created["code"])
        other = await service.authenticate(enrolled["link_public_id"], enrolled["credential"])
        assert other is not None
        await service.open_connection(other, foreign_hello)
        assert await service.authenticate(own.public_id, enrolled["credential"]) is None
        response = await apply(db, other, foreign_hello, event(job["run_id"], 1, "run.completed", output="foreign"))
        assert response == {"type": "discard", "run_id": job["run_id"]}
    finally:
        app.dependency_overrides.pop(current_principal)
    assert (await client.get(f"/api/handoffs/{job['run_id']}")).json()["state"] == "accepted"


async def test_failed_run_records_usage_and_revokes_token(client, db, drain_jobs):
    connected = hello()
    device = await connect(client, "Workstation", connected)
    job = await dispatch(client, db, device, connected, drain_jobs)
    run_id = job["run_id"]
    await apply(db, device, connected, event(run_id, 1, "run.started"))
    failure = event(run_id, 2, "run.failed", usage={"input_tokens": 7})
    assert await apply(db, device, connected, failure) == await apply(db, device, connected, failure)
    row = (await client.get(f"/api/handoffs/{run_id}")).json()
    assert row["state"] == "failed" and row["error"] == "The local harness ended before completing the handoff."
    assert row["usage"]["input_tokens"] == 7
    assert await links.verify_token(device.public_id, job["mcp"]["token"]) is None


@pytest.mark.parametrize("kind", ["run.completed", "run.failed", "run.cancelled"])
async def test_only_cancellation_confirms_stop_and_every_terminal_releases_the_slot(client, db, drain_jobs, kind):
    connected = hello()
    device = await connect(client, "Workstation", connected)
    job = await dispatch(client, db, device, connected, drain_jobs)
    run_id = job["run_id"]
    await apply(db, device, connected, event(run_id, 1, "run.started"))
    response = await client.post(f"/api/handoffs/{run_id}/cancel")
    assert response.json()["state"] == "stop_requested"
    async with db.transaction():
        assert await runs.poll(device, connected) == [{"type": "stop", "run_id": run_id}]
    terminal = event(run_id, 2, kind, output="Late answer", error="Late failure", usage={"input_tokens": 9})
    ack = await apply(db, device, connected, terminal)
    assert ack["type"] == "ack"
    assert await apply(db, device, connected, terminal) == ack
    assert await links.verify_token(device.public_id, job["mcp"]["token"]) is None
    assert await runs.unavailable_runs(device, connected.instance_id, [UUID(run_id)]) == [
        {"type": "discard", "run_id": run_id}
    ]
    late = event(run_id, 3, "run.cancelled")
    assert (await apply(db, device, connected, late))["type"] == "discard"
    row = (await client.get(f"/api/handoffs/{run_id}")).json()
    assert row["usage"]["input_tokens"] == 9
    if kind == "run.cancelled":
        assert row["state"] == "cancelled" and "acknowledged" in row["status_note"]
    else:
        assert row["state"] == "stop_requested" and row["result"] is None
        assert "did not cancel" in row["status_note"] == row["error"]
        events = (await client.get(f"/api/handoffs/{run_id}/events")).json()
        (report,) = [e["data"] for e in events if e["kind"] == "result" and e["data"].get("late")]
        assert (
            report.get("summary") == "Late answer" if kind == "run.completed" else report.get("error") == "Late failure"
        )
    await dispatch(client, db, device, connected, drain_jobs)


async def test_reconnect_replay_and_expired_lease(client, db, drain_jobs):
    connected = hello()
    device = await connect(client, "Replay workstation", connected)
    job = await dispatch(client, db, device, connected, drain_jobs)
    run_id = job["run_id"]
    token = job["mcp"]["token"]
    context = await links.verify_token(device.public_id, token)
    assert context is not None
    assert context.scopes == {"kb:read", "kb:write", "connectors:read", "connectors:write"}
    initialized = await client.post(
        job["mcp"]["path"],
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "bridge-test", "version": "1"},
            },
        },
    )
    assert initialized.status_code == 200
    assert '"serverInfo"' in initialized.text
    assert (await apply(db, device, connected, event(run_id, 1, "run.started")))["seq"] == 1
    transcript = event(run_id, 2, "message.delta", delta="Only once")
    assert (await apply(db, device, connected, transcript))["seq"] == 2
    await service.disconnect(device.tenant_id, device.link_id)
    await service.open_connection(device, connected)
    assert (await apply(db, device, connected, transcript))["seq"] == 2
    events = (await client.get(f"/api/handoffs/{run_id}/events")).json()
    assert [e["data"]["text"] for e in events if e["kind"] == "assistant"] == ["Only once"]

    replacement = hello()
    await service.open_connection(device, replacement)
    async with db.transaction():
        await service.locked_device(device)
        assert await runs.poll(device, replacement) == []
    forged = await apply(db, device, replacement, event(run_id, 3, "run.completed", output="new process"))
    assert forged["type"] == "discard"
    await db.execute(
        """
        UPDATE bridge_runs SET lease_expires_at = now() - interval '1 second'
        WHERE tenant_id = $1 AND handoff_id = $2
        """,
        device.tenant_id,
        UUID(run_id),
    )
    async with db.transaction():
        await service.locked_device(device)
        await runs.heartbeat(device, connected.instance_id, [UUID(run_id)])
    await jobs.sweep()
    assert (await client.get(f"/api/handoffs/{run_id}")).json()["state"] == "expired"
    assert await links.verify_token(device.public_id, token) is None
    assert (await apply(db, device, connected, event(run_id, 3, "run.completed", output="late")))["type"] == "discard"
