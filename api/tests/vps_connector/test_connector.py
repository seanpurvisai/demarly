import asyncio
import json
from uuid import UUID, uuid4

import pytest

from demarly import db
from demarly.auth import Principal
from demarly.core import links
from demarly.errors import ApiError, Unauthorized
from demarly.features.agents.connect_service import register
from demarly.features.connectors import approvals
from demarly.features.handoffs import service as handoffs
from demarly.features.handoffs.tools import IdArgs, handoff_accept
from demarly.features.vps_connector import mailbox, runs, service
from demarly.features.vps_connector.schemas import SCHEMA, CreateLink, Event, NudgeAck, Redeem
from demarly.mcp.registry import McpContext


async def pair(principal, *, harness="hermes", label="Hermes"):
    ticket = await service.create(principal, CreateLink(label=label, harness=harness))
    enrolled = await service.redeem(Redeem(code=ticket["code"], harness=harness), "peer")
    context = await links.verify_token(enrolled["link_public_id"], enrolled["mcp_token"])
    assert context
    ctx = McpContext(context)
    registration = await register(ctx.link, None)
    device = await service.authenticate(enrolled["link_public_id"], enrolled["socket_token"])
    assert device
    row = await service.lock(device.tenant_id, device.link_id)
    assert row
    assert row["agent_public_id"] == registration["agent_public_id"]
    return ticket, enrolled, device, ctx, row


async def test_code_expiry_atomic_use_and_rate_limit(principal):
    ticket = await service.create(principal, CreateLink(label="VPS", harness="hermes"))
    code = Redeem(code=ticket["code"], harness="hermes")
    row = await service.lock(principal.tenant_id, ticket["link_id"])
    assert row["code_hash"] == links.hash_token(code.code)
    assert 598 < (ticket["code_expires_at"] - handoffs.utcnow()).total_seconds() <= 600
    await db.execute(
        "UPDATE vps_devices SET code_expires_at = now() WHERE tenant_id = $1 AND link_id = $2",
        principal.tenant_id,
        ticket["link_id"],
    )
    with pytest.raises(Unauthorized):
        await service.redeem(code, "one-peer")
    fresh = await service.repair(principal.tenant_id, ticket["link_id"])
    body = Redeem(code=fresh["code"], harness="hermes")
    results = await asyncio.gather(
        service.redeem(body, "one-peer"),
        service.redeem(body, "one-peer"),
        return_exceptions=True,
    )
    assert sum(isinstance(item, dict) for item in results) == 1
    assert sum(isinstance(item, Unauthorized) for item in results) == 1
    # Set up a stable bucket without relying on the test's wall-clock position in a minute.
    await db.execute(
        "UPDATE vps_redemptions SET attempts = 12, minute = date_trunc('minute', now()) WHERE peer_hash = $1",
        links.hash_token("one-peer"),
    )
    with pytest.raises(ApiError) as limited:
        await service.redeem(body, "one-peer")
    assert limited.value.status_code == 429


async def test_repair_fences_socket_and_preserves_agent(client, principal, other_tenant):
    ticket, enrolled, old, ctx, record = await pair(principal)
    a, b = await asyncio.gather(register(ctx.link, None), register(ctx.link, None))
    assert a == b == {"agent_public_id": record["agent_public_id"], "product": "hermes"}
    first, _ = await service.open_connection(old)
    replacement, _ = await service.open_connection(old)
    await service.disconnect(old.tenant_id, old.link_id, first)
    assert (await service.lock(old.tenant_id, old.link_id))["connection_id"] == replacement

    owner = await db.fetchval("SELECT owner_user_id FROM tenants WHERE id = $1", other_tenant)
    other, foreign_enrolled, *_ = await pair(Principal(owner, other_tenant, ""))
    assert await service.authenticate(enrolled["link_public_id"], foreign_enrolled["socket_token"]) is None
    base = f"/api/vps/links/{other['link_id']}"
    assert (await client.post(base + "/repair")).status_code == 404
    assert (await client.delete(base)).status_code == 404
    assert [item["id"] for item in (await client.get("/api/vps/links")).json()["links"]] == [str(old.link_id)]

    fresh = await service.repair(old.tenant_id, ticket["link_id"])
    rotated = await service.redeem(Redeem(code=fresh["code"], harness="hermes"), "peer")
    assert await links.verify_token(enrolled["link_public_id"], enrolled["mcp_token"]) is None
    assert await service.authenticate(enrolled["link_public_id"], enrolled["socket_token"]) is None
    with pytest.raises(Unauthorized):
        await service.open_connection(old)
    with pytest.raises(Unauthorized):
        await register(ctx.link, None)  # already authenticated before rotation

    link = await links.verify_token(rotated["link_public_id"], rotated["mcp_token"])
    assert link and await register(link, None) == a
    new = await service.authenticate(rotated["link_public_id"], rotated["socket_token"])
    assert new
    await service.open_connection(new)
    await links.revoke_token(new.tenant_id, link.token_id)
    assert await links.verify_token(rotated["link_public_id"], rotated["mcp_token"]) is None
    assert await service.authenticate(rotated["link_public_id"], rotated["socket_token"]) == new
    await service.revoke(new.tenant_id, new.link_id, retire=False)
    assert await service.authenticate(rotated["link_public_id"], rotated["socket_token"]) is None
    with pytest.raises(Unauthorized):
        await service.open_connection(new)


async def sent_handoff(device, agent):
    row = await handoffs.create_handoff(device.tenant_id, agent_id=agent["agent_id"], title="Job", brief="Hello")
    return await handoffs.advance(device.tenant_id, row["id"], "sent")


async def test_job_carries_the_whole_brief(principal):
    _, _, device, _, agent = await pair(principal)
    brief = "\U0001f600" * 39_980 + " Final instruction."
    row = await handoffs.create_handoff(device.tenant_id, agent_id=agent["agent_id"], title="Long", brief=brief)
    await handoffs.advance(device.tenant_id, row["id"], "sent")
    async with db.transaction():
        await service.current(device)
        (job,) = await runs.poll(device, uuid4(), agent["agent_id"])
    assert brief in job["job"]["input"]
    # The connector stops reading at 256 KiB. JSON is sent as UTF-8, not ASCII escapes.
    assert len(json.dumps({"schema": SCHEMA, **job}, ensure_ascii=False).encode()) < 256 * 1024


async def test_run_replay_duplicate_and_tenant_fences(client, principal, other_tenant):
    _, _, device, _, agent = await pair(principal)
    owner = await db.fetchval("SELECT owner_user_id FROM tenants WHERE id = $1", other_tenant)
    _, _, foreign, _, other_agent = await pair(Principal(owner, other_tenant, ""))
    instance, different = uuid4(), uuid4()
    handoff = await sent_handoff(device, agent)

    async def poll(target, process, record):
        async with db.transaction():
            await service.current(target)
            return await runs.poll(target, process, record["agent_id"])

    first = await poll(device, instance, agent)
    assert len(first) == 1 and first[0]["run_id"] == str(handoff["id"])
    assert await poll(device, instance, agent) == first
    assert await poll(foreign, instance, other_agent) == []

    def event(seq, name, **data):
        return Event(schema=SCHEMA, type="event", run_id=handoff["id"], seq=seq, event=name, data=data)

    async def apply(target, process, incoming):
        async with db.transaction():
            await service.current(target)
            return await runs.event(target, process, incoming)

    started = event(1, "run.started", remote_id="run_1")
    assert (await apply(foreign, instance, started))["type"] == "discard"
    assert (await apply(device, different, started))["type"] == "discard"
    assert (await apply(device, instance, started))["seq"] == 1
    assert await poll(device, instance, agent) == []
    with pytest.raises(ValueError, match="sequence gap"):
        await apply(device, instance, event(3, "message.delta", delta="gap"))
    progress = event(2, "message.delta", delta="one event", hermes_seq=11)
    assert await apply(device, instance, progress) == await apply(device, instance, progress)
    resumed = await poll(device, different, agent)
    assert resumed == [runs.frame(
        "resume", run_id=str(handoff["id"]), idempotency_key=first[0]["idempotency_key"],
        seq=2, remote_id="run_1", hermes_seq=11,
    )]
    assert await poll(device, different, agent) == resumed
    assert (await apply(device, instance, event(3, "message.delta", delta="old socket")))["type"] == "discard"
    await apply(device, different, event(3, "tool.started", tool_call_id="a", tool_name="read"))
    failed = event(4, "tool.failed", tool_call_id="a", result="missing")
    assert await apply(device, different, failed) == await apply(device, different, failed)
    events = await handoffs.list_events(device.tenant_id, handoff["id"])
    assert sum(item["kind"] == "assistant" for item in events) == 1
    assert [(e["kind"], e["data"]) for e in events if e["kind"].startswith("tool_")] == [
        ("tool_call", {"tool_use_id": "a", "name": "read"}),
        ("tool_result", {"tool_use_id": "a", "content": "missing", "is_error": True}),
    ]
    terminal = event(5, "run.completed", output="result", settled=True)
    assert await apply(device, different, terminal) == await apply(device, different, terminal)
    done = await handoffs.get_handoff(device.tenant_id, handoff["id"])
    assert done["state"] == "done" and done["result"] == {"summary": "result", "citations": []}
    assert await db.fetchval("SELECT count(*) FROM vps_runs WHERE tenant_id = $1", device.tenant_id) == 1
    await service.revoke(device.tenant_id, device.link_id, retire=True)
    with pytest.raises(Unauthorized):
        await apply(device, instance, progress)


async def test_resume_before_first_event_reports_unknown_admission(principal):
    _, _, device, _, agent = await pair(principal)
    handoff = await sent_handoff(device, agent)
    original, replacement = uuid4(), uuid4()
    async with db.transaction():
        await service.current(device)
        first, = await runs.poll(device, original, agent["agent_id"])
    async with db.transaction():
        await service.current(device)
        resumed, = await runs.poll(device, replacement, agent["agent_id"])
        assert resumed == runs.frame(
            "resume", run_id=str(handoff["id"]), idempotency_key=first["idempotency_key"],
            seq=0, remote_id="", hermes_seq=None,
        )
        assert await runs.poll(device, replacement, agent["agent_id"]) == [resumed]
        reason = "Hermes admission outcome is unknown."
        event = Event(
            schema=SCHEMA, type="event", run_id=handoff["id"], seq=1, event="run.failed", data={"error": reason}
        )
        assert (await runs.event(device, replacement, event))["type"] == "ack"
    result = await handoffs.get_handoff(device.tenant_id, handoff["id"])
    assert result["state"] == "failed" and result["error"] == reason


async def test_mailbox_nudge_does_not_accept(client, principal):
    _, _, device, ctx, agent = await pair(principal, harness="mailbox")
    handoff = await sent_handoff(device, agent)
    messages = await mailbox.poll(device, agent["agent_id"], agent["agent_public_id"], agent["public_id"])
    assert len(messages) == 1 and messages[0]["wake"]["handoff"] == handoff["public_id"]
    assert "brief" not in messages[0]["wake"]
    ack = NudgeAck(schema=SCHEMA, type="nudge_ack", handoff_id=handoff["id"], revision=messages[0]["revision"])
    await mailbox.acknowledge(device, agent["agent_id"], ack)
    assert await mailbox.poll(device, agent["agent_id"], agent["agent_public_id"], agent["public_id"]) == []
    assert (await handoffs.get_handoff(device.tenant_id, handoff["id"]))["state"] == "sent"
    assert (await handoff_accept(ctx, IdArgs(id=handoff["public_id"])))["state"] == "accepted"


@pytest.mark.parametrize("unread_follow_up", [False, True])
async def test_mailbox_wakes_once_for_the_outcome_of_an_approved_write(principal, monkeypatch, unread_follow_up):
    _, _, device, ctx, agent = await pair(principal, harness="mailbox")
    handoff = await sent_handoff(device, agent)
    await handoff_accept(ctx, IdArgs(id=handoff["public_id"]))
    approval = await approvals.create_approval(
        device.tenant_id,
        kind="connector_write",
        title="Save a draft",
        payload={"tool": "LOCAL_DRAFT"},
        link_id=device.link_id,
        handoff_id=handoff["id"],
        agent_id=agent["agent_id"],
    )

    async def poll():
        return await mailbox.poll(device, agent["agent_id"], agent["agent_public_id"], agent["public_id"])

    async def acknowledge_one_wake():
        [message] = await poll()
        ack = NudgeAck(schema=SCHEMA, type="nudge_ack", handoff_id=handoff["id"], revision=message["revision"])
        await mailbox.acknowledge(device, agent["agent_id"], ack)
        assert await poll() == []

    if unread_follow_up:
        await handoffs.add_follow_up(device.tenant_id, handoff["id"], text="Use the short version")
        await acknowledge_one_wake()

    async def run_write(tenant_id, row, decided_by):
        assert row["status"] == "approved"
        assert await poll() == []
        if unread_follow_up:
            await handoffs.add_follow_up(device.tenant_id, handoff["id"], text="Check the dates too")
            await acknowledge_one_wake()
        return "executed", {"saved": True}, None

    monkeypatch.setattr(approvals, "_run_connector_write", run_write)
    await approvals.decide_approval(device.tenant_id, UUID(approval["id"]), approve=True, decided_by=principal.user_id)
    await acknowledge_one_wake()
    [latest] = await handoffs.read_approvals(device.tenant_id, handoff["id"])
    assert latest["data"]["status"] == "executed" and "note" not in latest["data"]
