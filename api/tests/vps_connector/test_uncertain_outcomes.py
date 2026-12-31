"""What Demarly does with a connector outcome that Hermes could not settle."""

from uuid import uuid4

import pytest

from demarly.features.handoffs import service as handoffs
from demarly.features.vps_connector import runs, service
from demarly.features.vps_connector.schemas import SCHEMA, Event
from tests.vps_connector.test_connector import pair, sent_handoff

INTERRUPTED = "Hermes reported that the run was interrupted."
REASON = "Hermes could not confirm the execution outcome. Resolve the unknown run in Hermes before retrying."


async def test_uncertain_outcome_fails_once_and_the_queue_continues(principal):
    _, _, device, _, agent = await pair(principal)
    instance = uuid4()
    first, second = await sent_handoff(device, agent), await sent_handoff(device, agent)

    async def poll():
        async with handoffs.db.transaction():
            await service.current(device)
            return await runs.poll(device, instance, agent["agent_id"])

    async def apply(handoff, seq, name, **data):
        async with handoffs.db.transaction():
            await service.current(device)
            incoming = Event(schema=SCHEMA, type="event", run_id=handoff["id"], seq=seq, event=name, data=data)
            return await runs.event(device, instance, incoming)

    assert [job["run_id"] for job in await poll()] == [str(first["id"])]
    await apply(first, 1, "run.started", remote_id="run_1")
    assert await poll() == []
    ack = await apply(first, 2, "run.failed", error=REASON, settled=False)
    assert (ack["type"], ack["seq"]) == ("ack", 2)
    failed = await handoffs.get_handoff(device.tenant_id, first["id"])
    assert (failed["state"], failed["error"]) == ("failed", REASON)

    commands = await poll()
    assert [(command["type"], command["run_id"]) for command in commands] == [("job", str(second["id"]))]


@pytest.mark.parametrize(
    ("kind", "settled", "detail", "note"),
    [
        ("run.failed", False, REASON, REASON),
        ("run.failed", False, INTERRUPTED, INTERRUPTED),
        ("run.failed", True, "Remote detail.", "The run failed, so the stop did not cancel it."),
        ("run.completed", True, "", "The run completed, so the stop did not cancel it."),
        ("run.cancelled", True, "", None),
    ],
)
async def test_pending_stop_releases_only_after_a_remote_outcome(principal, kind, settled, detail, note):
    _, _, device, _, agent = await pair(principal)
    tenant, instance = device.tenant_id, uuid4()
    first, second = await sent_handoff(device, agent), await sent_handoff(device, agent)
    run_id = first["id"]

    async def poll():
        async with handoffs.db.transaction():
            await service.current(device)
            return await runs.poll(device, instance, agent["agent_id"])

    async def apply(seq, name, **data):
        async with handoffs.db.transaction():
            await service.current(device)
            event = Event(schema=SCHEMA, type="event", run_id=run_id, seq=seq, event=name, data=data)
            return await runs.event(device, instance, event)

    assert [job["run_id"] for job in await poll()] == [str(run_id)]
    await apply(1, "run.started", remote_id="run_1")
    await handoffs.cancel_handoff(tenant, run_id)
    stop = [runs.frame("stop", run_id=str(run_id))]
    assert await poll() == stop
    await apply(2, "message.delta", delta="Still running")
    assert await poll() == stop

    ack = await apply(3, kind, settled=settled, error=detail)
    assert ack == runs.frame("ack", run_id=str(run_id), seq=3)
    assert await apply(3, kind, settled=settled, error=detail) == ack
    assert (await apply(4, "run.cancelled", settled=True))["type"] == "discard"
    row = await handoffs.get_handoff(tenant, run_id)
    if note:
        assert (row["state"], row["status_note"]) == ("stop_requested", note)
        events = await handoffs.list_events(tenant, run_id)
        assert events[-1]["data"] == {"text": note, "stop_confirmed": False}
    else:
        assert row["state"] == "cancelled"
    commands = await poll()
    assert [(cmd["type"], cmd["run_id"]) for cmd in commands] == [("job", str(second["id"]))]
    instance = uuid4()
    assert [(cmd["type"], cmd["run_id"]) for cmd in await poll()] == [("resume", str(second["id"]))]


async def test_connector_failure_without_a_remote_status_does_not_release_a_pending_stop(principal):
    _, _, device, _, agent = await pair(principal)
    instance = uuid4()
    first = await sent_handoff(device, agent)
    await sent_handoff(device, agent)
    async with handoffs.db.transaction():
        await service.current(device)
        await runs.poll(device, instance, agent["agent_id"])
    await handoffs.cancel_handoff(device.tenant_id, first["id"])
    async with handoffs.db.transaction():
        await service.current(device)
        event = Event(
            schema=SCHEMA, type="event", run_id=first["id"], seq=1, event="run.failed",
            data={"error": "Hermes execution identity changed."},
        )
        assert (await runs.event(device, instance, event))["type"] == "ack"
        assert await runs.poll(device, instance, agent["agent_id"]) == [runs.frame("stop", run_id=str(first["id"]))]
    row = await handoffs.get_handoff(device.tenant_id, first["id"])
    assert row["state"] == "stop_requested" and row["error"] is None
    await handoffs.sweep_leases(row["lease_expires_at"])
    closed = await handoffs.get_handoff(device.tenant_id, first["id"])
    assert closed["state"] == "cancelled" and "may still be working" in closed["status_note"]
