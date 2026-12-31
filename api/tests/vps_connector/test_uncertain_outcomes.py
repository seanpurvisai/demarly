"""What Demarly does with a connector outcome that Hermes could not settle."""

from uuid import uuid4

from demarly.features.handoffs import service as handoffs
from demarly.features.vps_connector import runs, service
from demarly.features.vps_connector.schemas import SCHEMA, Event
from tests.vps_connector.test_connector import pair, sent_handoff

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


async def test_uncertain_outcome_does_not_confirm_a_stop(principal):
    _, _, device, _, agent = await pair(principal)
    instance = uuid4()
    handoff = await sent_handoff(device, agent)
    async with handoffs.db.transaction():
        await service.current(device)
        await runs.poll(device, instance, agent["agent_id"])
    await handoffs.cancel_handoff(device.tenant_id, handoff["id"])
    async with handoffs.db.transaction():
        await service.current(device)
        incoming = Event(
            schema=SCHEMA, type="event", run_id=handoff["id"], seq=1, event="run.failed",
            data={"error": REASON, "settled": False},
        )
        assert (await runs.event(device, instance, incoming))["type"] == "ack"
    row = await handoffs.get_handoff(device.tenant_id, handoff["id"])
    assert row["state"] == "stop_requested"
