"""The handoff state machine, leases, queueing and dispatch, against real Postgres."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from demarly import jobs
from demarly import secrets as secret_store
from demarly.adapters.base import DispatchContext, DispatchResult, Usage
from demarly.errors import BadRequest, NotFound
from demarly.features.handoffs import dispatch, service
from demarly.features.handoffs.states import STATES, TERMINAL_STATES, TRANSITIONS
from demarly.testing import override_adapter
from tests.handoffs.support import ScriptedAdapter, events_of, make_agent, messages_of, row_of, state_of


async def _create(tenant, agent, **kwargs) -> dict:
    kwargs.setdefault("title", "Draft the launch post")
    kwargs.setdefault("brief", "Write 200 words about the launch.")
    return await service.create_handoff(tenant, agent_id=agent["id"], **kwargs)


async def _sent(tenant, agent, **kwargs) -> dict:
    handoff = await _create(tenant, agent, **kwargs)
    await jobs.drain()
    assert await state_of(tenant, handoff["id"]) == "sent"
    return handoff


async def _force(tenant, handoff_id, state: str) -> None:
    """Put a handoff into a state directly, to test what may leave it."""
    await service.db.execute(
        "UPDATE handoffs SET state = $3 WHERE tenant_id = $1 AND id = $2", tenant, handoff_id, state
    )


# --- transitions ---------------------------------------------------------------------------


def test_the_state_vocabulary_is_the_spec_one():
    assert set(STATES) == {
        "queued",
        "sent",
        "accepted",
        "working",
        "needs_input",
        "done",
        "failed",
        "cancelled",
        "stop_requested",
        "expired",
    }
    assert set(TRANSITIONS) == set(STATES)
    for state in TERMINAL_STATES:
        assert TRANSITIONS[state] == frozenset()  # terminal states are final
    assert "accepted" not in TRANSITIONS["queued"]  # sent is not accepted, and queued is neither


async def test_every_legal_move_is_allowed_and_every_other_move_is_rejected(tenant, agent):
    for origin in STATES:
        for target in STATES:
            handoff = await _create(tenant, agent)
            await _force(tenant, handoff["id"], origin)
            if target in TRANSITIONS[origin]:
                row = await service.transition(tenant, handoff["id"], target)
                assert row["state"] == target
                assert row["state_version"] == 1
            else:
                with pytest.raises(service.IllegalTransition) as caught:
                    await service.transition(tenant, handoff["id"], target)
                assert caught.value.code == "illegal_transition"
                assert await state_of(tenant, handoff["id"]) == origin


async def test_each_transition_appends_a_gapless_state_event_and_publishes(tenant, agent, thread, hub):
    from demarly.events import handoff_topic, publish, subscription, thread_topic

    handoff = await _create(tenant, agent, thread_id=thread["id"])
    # PostgreSQL commits before the listener necessarily drains the creator's notifications.
    # Wait for a later marker so the four events below can only come from the transition.
    marker = f"created:{handoff['id']}"
    async with subscription(tenant, [marker]) as created:
        await publish(tenant, marker)
        await created.get(timeout=5)
    topics = [handoff_topic(handoff["id"]), thread_topic(thread["id"]), "tenant"]
    async with subscription(tenant, topics) as sub:
        await service.transition(tenant, handoff["id"], "sent", reason="test")
        seen = [await sub.get(timeout=5) for _ in range(4)]
    by_topic = {(e.topic.split(":")[0], e.event) for e in seen}
    assert by_topic == {("handoff", "event"), ("handoff", "handoff"), ("thread", "handoff"), ("tenant", "handoff")}
    sequenced = next(e for e in seen if e.event == "event")
    assert sequenced.seq == 2 and sequenced.payload["event"]["data"] == {
        "state": "sent",
        "from": "queued",
        "reason": "test",
    }
    assert all(e.payload["handoff"]["state"] == "sent" for e in seen if e.event == "handoff")

    await service.transition(tenant, handoff["id"], "accepted")
    await service.append_event(tenant, handoff["id"], "assistant", {"text": "hello"})
    await service.transition(tenant, handoff["id"], "done", fields={"result": {"summary": "x"}})
    events = await events_of(tenant, handoff["id"])
    assert [e["seq"] for e in events] == [1, 2, 3, 4, 5]
    assert [e["kind"] for e in events] == ["state", "state", "state", "assistant", "state"]
    assert [e["data"]["state"] for e in events if e["kind"] == "state"] == ["queued", "sent", "accepted", "done"]
    row = await row_of(tenant, handoff["id"])
    assert (row["state_version"], row["last_event_seq"]) == (3, 5)


async def test_two_racers_compare_and_set_one_wins(tenant, agent):
    handoff = await _sent(tenant, agent)
    row = await row_of(tenant, handoff["id"])

    async def racer(target: str):
        return await service.transition(tenant, handoff["id"], target, expected_version=row["state_version"])

    results = await asyncio.gather(racer("accepted"), racer("failed"), return_exceptions=True)
    winners = [r for r in results if isinstance(r, dict)]
    losers = [r for r in results if isinstance(r, Exception)]
    assert len(winners) == 1 and len(losers) == 1
    assert isinstance(losers[0], service.StaleState) and losers[0].code == "stale_state"
    final = await row_of(tenant, handoff["id"])
    assert final["state"] == winners[0]["state"]
    assert final["state_version"] == row["state_version"] + 1
    states = [e["data"]["state"] for e in await events_of(tenant, handoff["id"]) if e["kind"] == "state"]
    assert states == ["queued", "sent", final["state"]]  # the loser left no event behind


async def test_many_racers_on_the_same_version_still_produce_one_winner(tenant, agent):
    handoff = await _sent(tenant, agent)
    version = (await row_of(tenant, handoff["id"]))["state_version"]
    results = await asyncio.gather(
        *(service.transition(tenant, handoff["id"], "accepted", expected_version=version) for _ in range(6)),
        return_exceptions=True,
    )
    assert sum(isinstance(r, dict) for r in results) == 1
    assert all(isinstance(r, service.StaleState) for r in results if not isinstance(r, dict))


async def test_terminal_states_are_final(tenant, agent):
    handoff = await _sent(tenant, agent)
    await service.finalize(tenant, handoff["id"], "failed", error="boom")
    row, changed = await service.finalize(tenant, handoff["id"], "done", result={"summary": "late"})
    assert (row["state"], changed) == ("failed", False)
    assert row["result"] is None
    cancelled = await service.cancel_handoff(tenant, handoff["id"])
    assert cancelled["state"] == "failed"


# --- create --------------------------------------------------------------------------------


async def test_create_queues_dispatches_and_writes_the_thread_card(tenant, agent, thread):
    handoff = await _create(tenant, agent, thread_id=thread["id"], context={"citations": ["SRC-01-P01"]})
    assert handoff["state"] == "queued" and handoff["open"] is True
    assert handoff["public_id"].startswith("ho_") and handoff["display_id"] == "HO-0001"
    assert handoff["agent_name"] == "Hermes" and handoff["citations"] == ["SRC-01-P01"]
    assert handoff["cost_usd"] is None and handoff["cost_status"] == "unknown" and handoff["usage"] is None

    card = (await messages_of(tenant, thread["id"]))[-1]
    assert card["kind"] == "handoff" and card["data"]["handoff_id"] == str(handoff["id"])
    assert "handoff" not in card["data"]  # the live snapshot is added when messages are read

    assert await jobs.drain() >= 1
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "sent" and row["wake_status"] == "none"
    assert row["lease_expires_at"] - row["sent_at"] == timedelta(minutes=10)
    assert row["accepted_at"] is None  # sent is not accepted


async def test_create_is_idempotent_on_the_key(tenant, agent, thread):
    first = await _create(tenant, agent, thread_id=thread["id"], idempotency_key="msg:1")
    again = await _create(tenant, agent, thread_id=thread["id"], idempotency_key="msg:1", title="Something else")
    assert again["id"] == first["id"] and again["title"] == first["title"]
    racers = await asyncio.gather(*(_create(tenant, agent, idempotency_key="msg:2") for _ in range(5)))
    assert len({r["id"] for r in racers}) == 1
    assert await service.db.fetchval("SELECT count(*) FROM handoffs WHERE tenant_id = $1", tenant) == 2
    assert len([m for m in await messages_of(tenant, thread["id"]) if m["kind"] == "handoff"]) == 1
    other = await _create(tenant, agent, idempotency_key="msg:3")
    assert other["id"] != first["id"]


async def test_create_validates_and_stays_inside_the_tenant(tenant, other_tenant, agent, thread):
    theirs = await make_agent(other_tenant, name="Theirs")
    with pytest.raises(NotFound):
        await service.create_handoff(tenant, agent_id=theirs["id"], title="x", brief="y")
    with pytest.raises(NotFound):
        await service.create_handoff(other_tenant, agent_id=theirs["id"], title="x", brief="y", thread_id=thread["id"])
    with pytest.raises(BadRequest):
        await service.create_handoff(tenant, agent_id=agent["id"], title="   ", brief="y")
    orchestrator = await make_agent(tenant, name="Relay", is_orchestrator=True)
    with pytest.raises(BadRequest) as caught:
        await service.create_handoff(tenant, agent_id=orchestrator["id"], title="x", brief="y")
    assert caught.value.code == "orchestrator_target"

    mine = await _create(tenant, agent)
    assert await service.get_handoff(other_tenant, mine["id"]) is None
    assert await service.resolve_ref(other_tenant, mine["public_id"]) is None
    assert await service.list_handoffs(other_tenant) == []
    assert await service.list_events(other_tenant, mine["id"]) == []
    with pytest.raises(NotFound):
        await service.cancel_handoff(other_tenant, mine["id"])
    with pytest.raises(NotFound):
        await service.transition(other_tenant, mine["id"], "sent")
    with pytest.raises(NotFound):
        await service.post_handoff_note(other_tenant, mine["id"], kind="note", data={"text": "x"})
    assert await state_of(tenant, mine["id"]) == "queued"


# --- queueing ------------------------------------------------------------------------------


async def test_one_active_handoff_per_agent_the_rest_wait_their_turn(tenant, agent):
    first = await _create(tenant, agent, title="First")
    second = await _create(tenant, agent, title="Second")
    third = await _create(tenant, agent, title="Third")
    await jobs.drain()
    assert [await state_of(tenant, h["id"]) for h in (first, second, third)] == ["sent", "queued", "queued"]
    waiting = await row_of(tenant, second["id"])
    assert waiting["status_note"] == "Waiting for Hermes to finish HO-0001."

    await service.advance(tenant, first["id"], "accepted")
    await jobs.drain()
    assert await state_of(tenant, second["id"]) == "queued"  # still busy

    await service.finalize(tenant, first["id"], "done", result={"summary": "ok"})
    await jobs.drain()
    assert [await state_of(tenant, h["id"]) for h in (second, third)] == ["sent", "queued"]
    assert (await row_of(tenant, second["id"]))["status_note"] is None
    assert (await row_of(tenant, third["id"]))["status_note"] == "Waiting for Hermes to finish HO-0002."

    await service.finalize(tenant, second["id"], "failed", error="no")
    await jobs.drain()
    assert await state_of(tenant, third["id"]) == "sent"


async def test_the_limit_is_configurable_per_agent(tenant, link):
    wide = await make_agent(tenant, name="Wide", link=link, adapter_config={"max_active_handoffs": 2})
    handoffs = [await _create(tenant, wide, title=f"Job {i}") for i in range(3)]
    await jobs.drain()
    assert [await state_of(tenant, h["id"]) for h in handoffs] == ["sent", "sent", "queued"]
    assert dispatch.max_active({"adapter_config": {"max_active_handoffs": "nonsense"}}) == 1
    assert dispatch.max_active({"adapter_config": {}}) == 1


async def test_a_paused_agent_keeps_the_handoff_queued_and_says_why(tenant, link):
    paused = await make_agent(tenant, name="Sleepy", link=link, status="paused")
    await service.db.execute("UPDATE agents SET paused_at = now() WHERE id = $1", paused["id"])
    handoff = await _create(tenant, paused)
    await jobs.drain()
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "queued" and row["dispatching_since"] is None
    assert row["status_note"] == "Sleepy is paused. This handoff will be sent when it is resumed."

    await dispatch.sweep()  # still paused: nothing is queued for it
    assert await jobs.drain() == 0

    await service.db.execute("UPDATE agents SET paused_at = NULL, status = 'ready' WHERE id = $1", paused["id"])
    counts = await dispatch.sweep()
    assert counts["kicked"] == 1
    await jobs.drain()
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "sent" and row["status_note"] is None


async def test_an_offline_agent_without_a_wake_waits_until_it_checks_in(tenant, link):
    from demarly.features.handoffs.tools import InboxArgs, handoff_inbox
    from tests.handoffs.support import link_ctx

    away = await make_agent(tenant, name="Duet", link=link, status="offline")
    handoff = await _create(tenant, away)
    await jobs.drain()
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "queued"
    assert row["status_note"] == "Duet is offline. It will receive this handoff the next time it checks its inbox."

    inbox = await handoff_inbox(link_ctx(link), InboxArgs(agent="Duet"))
    assert [item["id"] for item in inbox["items"]] == [handoff["public_id"]]
    assert inbox["items"][0]["state"] == "sent" and inbox["items"][0]["kind"] == "new"
    assert await service.db.fetchval("SELECT status FROM agents WHERE id = $1", away["id"]) == "ready"


async def test_a_disabled_link_keeps_the_handoff_queued(tenant, link, agent):
    await service.db.execute("UPDATE agent_links SET status = 'disabled' WHERE id = $1", link["id"])
    handoff = await _create(tenant, agent)
    await jobs.drain()
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "queued" and "is disabled" in row["status_note"]


async def test_an_agent_whose_adapter_is_not_installed_fails_clearly(tenant, link, thread):
    gateway = await make_agent(tenant, name="Claw", link=link, adapter_type="openclaw_gateway")
    handoff = await _create(tenant, gateway, thread_id=thread["id"])
    await jobs.drain()
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "failed"
    assert row["error"] == (
        "Claw uses the openclaw_gateway adapter, which is not installed in this build. The handoff was not sent."
    )
    result = (await messages_of(tenant, thread["id"]))[-1]
    assert result["kind"] == "result" and result["data"]["outcome"] == "failed"
    assert "openclaw_gateway adapter" in result["body"]


async def test_a_deleted_agent_fails_its_open_handoffs(tenant, link):
    doomed = await make_agent(tenant, name="Doomed", link=link)
    sent = await _sent(tenant, doomed)
    queued = await _create(tenant, doomed)
    await service.db.execute("DELETE FROM agents WHERE id = $1", doomed["id"])
    await dispatch.sweep()
    assert await state_of(tenant, sent["id"]) == "failed"
    assert await state_of(tenant, queued["id"]) == "failed"
    assert (await row_of(tenant, sent["id"]))["agent_name"] == "Doomed"  # history survives the delete


# --- leases --------------------------------------------------------------------------------


async def test_an_unaccepted_send_goes_back_to_the_queue_once_then_expires(tenant, agent, thread):
    handoff = await _sent(tenant, agent, thread_id=thread["id"])
    now = service.utcnow()

    assert (await service.sweep_leases(now + timedelta(minutes=9)))["requeued"] == 0
    assert await state_of(tenant, handoff["id"]) == "sent"

    counts = await dispatch.sweep(now + timedelta(minutes=11))
    assert counts["requeued"] == 1
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "queued" and row["requeue_count"] == 1 and row["lease_expires_at"] is None
    assert "did not pick this up within 10 minutes" in row["status_note"]
    told = [m for m in await messages_of(tenant, thread["id"]) if m["kind"] == "system"]
    assert len(told) == 1 and "HO-0001: Hermes did not pick this up within 10 minutes" in told[0]["body"]

    await jobs.drain()  # sent once more
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "sent" and row["dispatch_attempts"] == 2

    counts = await dispatch.sweep(service.utcnow() + timedelta(minutes=11))
    assert counts["expired"] == 1
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "expired" and row["finished_at"] is not None
    assert row["error"] == "Hermes did not accept this handoff. It was sent twice and waited 10 minutes each time."
    last = (await messages_of(tenant, thread["id"]))[-1]
    assert last["kind"] == "result" and last["data"]["outcome"] == "expired"
    states = [e["data"]["state"] for e in await events_of(tenant, handoff["id"]) if e["kind"] == "state"]
    assert states == ["queued", "sent", "queued", "sent", "expired"]


async def test_an_accepted_handoff_holds_a_two_hour_lease_renewed_by_progress(tenant, agent):
    handoff = await _sent(tenant, agent)
    t0 = service.utcnow()
    row = await service.advance(tenant, handoff["id"], "accepted", now=t0)
    assert row["lease_expires_at"] == t0 + timedelta(hours=2)
    assert row["lease_cap_at"] == t0 + timedelta(hours=24)

    assert (await service.sweep_leases(t0 + timedelta(minutes=119)))["expired"] == 0

    # Progress at 1h30 pushes the lease to 3h30.
    await service.append_event(
        tenant, handoff["id"], "assistant", {"text": "still at it"}, renew_lease=True, now=t0 + timedelta(minutes=90)
    )
    assert (await row_of(tenant, handoff["id"]))["lease_expires_at"] == t0 + timedelta(minutes=210)
    assert (await service.sweep_leases(t0 + timedelta(minutes=200)))["expired"] == 0
    assert await state_of(tenant, handoff["id"]) == "accepted"

    assert (await service.sweep_leases(t0 + timedelta(minutes=211)))["expired"] == 1
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "expired"
    assert row["error"] == "Hermes stopped reporting progress, so its 2-hour lease ran out."


async def test_the_lease_cannot_be_renewed_past_twenty_four_hours(tenant, agent):
    handoff = await _sent(tenant, agent)
    t0 = service.utcnow()
    await service.advance(tenant, handoff["id"], "working", now=t0)
    for hours in (1.5, 3, 4.5, 23):
        await service.append_event(
            tenant, handoff["id"], "assistant", {"text": "…"}, renew_lease=True, now=t0 + timedelta(hours=hours)
        )
    assert (await row_of(tenant, handoff["id"]))["lease_expires_at"] == t0 + timedelta(hours=24)
    assert (await service.sweep_leases(t0 + timedelta(hours=23, minutes=59)))["expired"] == 0
    assert (await service.sweep_leases(t0 + timedelta(hours=24, seconds=1)))["expired"] == 1
    assert (await row_of(tenant, handoff["id"]))["error"] == (
        "Hermes held this handoff for 24 hours without finishing it."
    )


async def test_waiting_for_the_user_suspends_the_lease(tenant, agent):
    handoff = await _sent(tenant, agent)
    t0 = service.utcnow()
    await service.advance(tenant, handoff["id"], "accepted", now=t0)
    row = await service.ask(tenant, handoff["id"], "Which region?", now=t0 + timedelta(hours=1))
    assert row["state"] == "needs_input" and row["lease_expires_at"] is None
    assert (await service.sweep_leases(t0 + timedelta(days=3)))["expired"] == 0
    assert await state_of(tenant, handoff["id"]) == "needs_input"

    # The answer arrives 30 hours later: the agent still gets one full lease.
    late = t0 + timedelta(hours=30)
    await service.answer_handoff(tenant, handoff["id"], text="EU", now=late)
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "working" and row["lease_expires_at"] == late + timedelta(hours=2)


async def test_the_sweep_is_registered_as_a_recurring_task_and_survives_restarts(tenant, agent):
    spec = jobs.registered_recurring()["handoffs.sweep"]
    assert spec.every == 30
    handoff = await _sent(tenant, agent)
    # Simulate downtime: the lease lapsed long ago, nothing in memory knows about it.
    await service.db.execute(
        "UPDATE handoffs SET lease_expires_at = now() - interval '3 hours', requeue_count = 1 WHERE id = $1",
        handoff["id"],
    )
    assert await jobs.run_recurring("handoffs.sweep", force=True) is True
    assert await state_of(tenant, handoff["id"]) == "expired"
    status = await service.db.fetchrow("SELECT last_status FROM recurring_tasks WHERE name = 'handoffs.sweep'")
    assert status["last_status"] == "ok"


async def test_a_sweep_that_loses_the_race_to_an_accept_changes_nothing(tenant, agent):
    handoff = await _sent(tenant, agent)
    stale = await row_of(tenant, handoff["id"])
    await service.advance(tenant, handoff["id"], "accepted")  # the agent got there first
    with pytest.raises(service.StaleState):
        await service._expire_one(stale, service.utcnow() + timedelta(minutes=11))
    assert await state_of(tenant, handoff["id"]) == "accepted"


async def test_a_sweep_rechecks_the_deadline_after_a_concurrent_renewal(tenant, agent):
    handoff = await _sent(tenant, agent)
    now = service.utcnow()
    stale = await service.advance(tenant, handoff["id"], "working", now=now)
    renewed = now + timedelta(hours=1)
    await service.append_event(tenant, handoff["id"], "assistant", renew_lease=True, now=renewed)
    assert await service._expire_one(stale, now + timedelta(hours=2, minutes=1)) is None
    assert await state_of(tenant, handoff["id"]) == "working"


# --- dispatch through a push adapter -------------------------------------------------------


async def test_dispatch_feeds_events_usage_and_the_session_into_the_handoff(tenant, link, thread):
    hermes = await make_agent(tenant, name="Runner", link=link, adapter_type="runs_http")
    await secret_store.put_secret(tenant, f"agent/{hermes['id']}/api_key", "s3cret")

    async def script(ctx: DispatchContext) -> DispatchResult:
        await ctx.on_event("state", {"state": "sent"})
        await ctx.on_event("state", {"state": "working"})
        await ctx.on_event("assistant", {"text": "Looking at it"})
        await ctx.on_event("tool_call", {"name": "kb_search", "input": {"query": "launch"}})
        await ctx.on_event("made_up_kind", {"text": "odd"})
        await ctx.on_usage(Usage(input_tokens=10, output_tokens=5, cost_usd=Decimal("0.0012"), cost_status="reported"))
        return DispatchResult(
            "done",
            output={"text": "All done", "citations": ["SRC-01-P02"]},
            session_id="sess-1",
            remote_id="run-9",
            usage=Usage(
                input_tokens=120,
                output_tokens=40,
                cost_usd=Decimal("0.0123"),
                cost_status="reported",
                model="hermes-3",
                provider="nous",
            ),
        )

    adapter = ScriptedAdapter(script)
    with override_adapter("runs_http", adapter):
        handoff = await _create(tenant, hermes, thread_id=thread["id"])
        await jobs.drain()
        row = await row_of(tenant, handoff["id"])
        assert row["state"] == "done" and row["result"] == {
            "text": "All done",
            "citations": ["SRC-01-P02"],
            "summary": "All done",
        }
        assert row["usage"]["input_tokens"] == 120 and row["usage"]["model"] == "hermes-3"
        assert row["cost_usd"] == Decimal("0.012300") and row["cost_status"] == "reported"
        assert row["remote_id"] == "run-9" and row["accepted_at"] is not None

        ctx = adapter.contexts[0]
        assert ctx.secrets == {"api_key": "s3cret"} and ctx.session_id is None and ctx.attempt == 1
        assert ctx.handoff["id"] == handoff["id"] and ctx.agent["name"] == "Runner" and ctx.link["id"] == link["id"]

        events = await events_of(tenant, handoff["id"])
        assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
        kinds = [e["kind"] for e in events]
        assert kinds == [
            "state",  # queued
            "state",  # sent
            "state",  # accepted
            "state",  # working
            "assistant",
            "tool_call",
            "system",  # unknown kinds are normalised
            "usage",
            "usage",
            "state",  # done
        ]
        assert events[6]["data"] == {"text": "odd", "kind": "made_up_kind"}

        usage_row = await service.db.fetchrow("SELECT * FROM usage_events WHERE handoff_id = $1", handoff["id"])
        assert usage_row["cost_usd"] == Decimal("0.012300") and usage_row["input_tokens"] == 120

        result = (await messages_of(tenant, thread["id"]))[-1]
        assert (result["kind"], result["author_type"], result["body"]) == ("result", "agent", "All done")
        assert result["data"]["citations"] == ["SRC-01-P02"]

        # The next handoff in the same thread continues the remote session.
        await _create(tenant, hermes, thread_id=thread["id"], title="And then")
        await jobs.drain()
        assert adapter.contexts[1].session_id == "sess-1"
        # Another thread has its own session.
        await _create(tenant, hermes, title="Elsewhere")
        await jobs.drain()
        assert adapter.contexts[2].session_id is None


async def test_missing_usage_is_recorded_as_unknown_never_as_zero(tenant, link):
    quiet = await make_agent(tenant, name="Quiet", link=link, adapter_type="runs_http")
    with override_adapter("runs_http", ScriptedAdapter()):
        handoff = await _create(tenant, quiet)
        await jobs.drain()
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "done"
    assert (row["usage"], row["cost_usd"], row["cost_status"]) == (None, None, "unknown")
    usage_row = await service.db.fetchrow("SELECT * FROM usage_events WHERE handoff_id = $1", handoff["id"])
    assert (usage_row["cost_usd"], usage_row["input_tokens"], usage_row["cost_status"]) == (None, None, "unknown")

    # Tokens without a cost: the cost stays unknown.
    await service.record_usage(tenant, handoff["id"], Usage(input_tokens=7, cost_status="reported"))
    row = await row_of(tenant, handoff["id"])
    assert row["usage"]["input_tokens"] == 7 and row["cost_usd"] is None and row["cost_status"] == "unknown"


async def test_an_interrupted_send_is_never_replayed(tenant, link):
    runner = await make_agent(tenant, name="Runner", link=link, adapter_type="runs_http")
    adapter = ScriptedAdapter()
    with override_adapter("runs_http", adapter):
        handoff = await _create(tenant, runner)
        # The worker died after claiming: the claim is set, nobody knows whether anything was sent.
        job_id = await service.db.fetchval(
            "SELECT id FROM jobs WHERE tenant_id = $1 AND kind = 'handoffs.dispatch'", tenant
        )
        await service.db.execute(
            "UPDATE handoffs SET dispatching_since = now(), dispatching_by = $2, dispatch_attempts = 1 WHERE id = $1",
            handoff["id"],
            job_id,
        )
        await jobs.drain()  # the same job, run again after the crash
        assert adapter.contexts == []
        row = await row_of(tenant, handoff["id"])
        assert row["state"] == "sent" and row["wake_status"] == "unknown" and row["dispatching_since"] is None
        notes = [e["data"]["text"] for e in await events_of(tenant, handoff["id"]) if e["kind"] == "system"]
        assert notes == [dispatch.UNCERTAIN_NOTE]

        # Same thing when the job itself is gone and only the sweep is left to notice.
        second = await _create(tenant, await make_agent(tenant, name="Other", link=link, adapter_type="runs_http"))
        await service.db.execute("DELETE FROM jobs WHERE tenant_id = $1", tenant)
        await service.db.execute(
            "UPDATE handoffs SET dispatching_since = now() - interval '6 minutes', dispatching_by = $2 WHERE id = $1",
            second["id"],
            uuid4(),
        )
        counts = await dispatch.sweep()
        assert counts["uncertain"] == 1 and adapter.contexts == []
        assert await state_of(tenant, second["id"]) == "sent"

        # A claim whose job is still alive is somebody's send in flight: the sweep leaves it alone.
        third = await _create(tenant, await make_agent(tenant, name="Third", link=link, adapter_type="runs_http"))
        live = await service.db.fetchval(
            "UPDATE jobs SET status = 'running', locked_at = now() WHERE tenant_id = $1 RETURNING id", tenant
        )
        await service.db.execute(
            "UPDATE handoffs SET dispatching_since = now() - interval '6 minutes', dispatching_by = $2 WHERE id = $1",
            third["id"],
            live,
        )
        assert (await dispatch.sweep())["uncertain"] == 0
        assert await state_of(tenant, third["id"]) == "queued"
        await service.db.execute("DELETE FROM jobs WHERE tenant_id = $1", tenant)

        # Even the accept-timeout requeue must not resend an uncertain attempt.
        assert (await dispatch.sweep(service.utcnow() + timedelta(minutes=11)))["requeued"] == 2
        await jobs.drain()
        assert adapter.contexts == []
        assert (await dispatch.sweep(service.utcnow() + timedelta(minutes=11)))["expired"] == 2


async def test_an_adapter_that_raises_fails_the_handoff_without_a_retry(tenant, link):
    runner = await make_agent(tenant, name="Runner", link=link, adapter_type="runs_http")

    async def explode(ctx: DispatchContext) -> DispatchResult:
        raise RuntimeError("socket closed")

    adapter = ScriptedAdapter(explode)
    with override_adapter("runs_http", adapter):
        handoff = await _create(tenant, runner)
        await jobs.drain()
        await dispatch.sweep()
        await jobs.drain()
    assert len(adapter.contexts) == 1
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "failed" and "stopped unexpectedly (RuntimeError)" in row["error"]
    assert "not known whether the agent received" in row["error"]


async def test_only_a_certain_non_delivery_is_retried_and_only_a_few_times(tenant, link):
    runner = await make_agent(tenant, name="Runner", link=link, adapter_type="runs_http")

    async def refuse(ctx: DispatchContext) -> DispatchResult:
        return DispatchResult("failed", error="Connection refused.", error_code="unreachable", retryable=True)

    adapter = ScriptedAdapter(refuse)
    with override_adapter("runs_http", adapter):
        handoff = await _create(tenant, runner)
        await jobs.drain()
        row = await row_of(tenant, handoff["id"])
        assert row["state"] == "queued" and row["dispatching_since"] is None
        assert row["status_note"] == "Could not reach Runner: Connection refused. Trying again shortly."
        for _ in range(4):
            await dispatch.sweep()
            await jobs.drain()
        assert [c.attempt for c in adapter.contexts] == [1, 2, 3]
        row = await row_of(tenant, handoff["id"])
        assert row["state"] == "failed" and row["error"] == "Connection refused."

        # Not retryable: fails at once.
        async def reject(ctx: DispatchContext) -> DispatchResult:
            return DispatchResult("failed", error="Bad credentials.", error_code="unauthorized")

        adapter.script = reject
        other = await _create(tenant, runner)
        await jobs.drain()
        assert (await row_of(tenant, other["id"]))["state"] == "failed"
        assert len(adapter.contexts) == 4


# --- cancel --------------------------------------------------------------------------------


async def test_cancelling_before_it_was_sent_is_immediate(tenant, agent, thread):
    blocker = await _sent(tenant, agent)
    waiting = await _create(tenant, agent, thread_id=thread["id"])
    await jobs.drain()
    cancelled = await service.cancel_handoff(tenant, waiting["id"])
    assert cancelled["state"] == "cancelled" and cancelled["status_note"] == "Withdrawn before the agent picked it up."
    assert (await messages_of(tenant, thread["id"]))[-1]["data"]["outcome"] == "cancelled"
    assert await state_of(tenant, blocker["id"]) == "sent"


async def test_cancel_on_a_mailbox_agent_stays_honest(tenant, agent, thread):
    handoff = await _sent(tenant, agent, thread_id=thread["id"])
    await service.advance(tenant, handoff["id"], "working")
    queued_behind = await _create(tenant, agent, title="Next")

    stopped = await service.cancel_handoff(tenant, handoff["id"], requested_by=uuid4())
    assert stopped["state"] == "stop_requested"  # not cancelled: nobody confirmed anything
    assert stopped["status_note"] == "Stop requested. The agent may still be working in its own app."
    assert stopped["open"] is True and stopped["finished_at"] is None
    row = await row_of(tenant, handoff["id"])
    assert row["lease_expires_at"] - row["stop_requested_at"] == timedelta(minutes=10)
    notes = [e["data"] for e in await events_of(tenant, handoff["id"]) if e["kind"] == "system"]
    assert notes[-1] == {"text": stopped["status_note"], "stop_confirmed": False}
    assert not [m for m in await messages_of(tenant, thread["id"]) if m["kind"] == "result"]

    # Asking again changes nothing, and the user has moved on: the next handoff goes out.
    assert (await service.cancel_handoff(tenant, handoff["id"]))["state"] == "stop_requested"
    await jobs.drain()
    assert await state_of(tenant, queued_behind["id"]) == "sent"

    # The agent never acknowledges: when the stop window lapses the handoff is cancelled, still honestly.
    counts = await service.sweep_leases(service.utcnow() + timedelta(minutes=11))
    assert counts["cancelled"] == 1
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "cancelled"
    assert row["status_note"] == "Stopped. The agent did not acknowledge, so it may still be working in its own app."
    last = (await messages_of(tenant, thread["id"]))[-1]
    assert last["kind"] == "result" and last["data"]["outcome"] == "cancelled"


async def test_cancel_is_final_when_the_adapter_confirms(tenant, link):
    runner = await make_agent(tenant, name="Runner", link=link, adapter_type="runs_http")

    async def start(ctx: DispatchContext) -> DispatchResult:
        return DispatchResult("sent", delivered=True, remote_id="run-1")

    adapter = ScriptedAdapter(start, confirm_stop=True)
    with override_adapter("runs_http", adapter):
        handoff = await _create(tenant, runner)
        await jobs.drain()
        assert (await row_of(tenant, handoff["id"]))["wake_status"] == "delivered"
        cancelled = await service.cancel_handoff(tenant, handoff["id"])
        assert cancelled["state"] == "cancelled" and cancelled["status_note"] == "Stopped on the agent."
        assert adapter.stops[0].remote_id == "run-1" and adapter.stops[0].handoff["id"] == handoff["id"]

        adapter.confirm_stop = False
        second = await _create(tenant, runner)
        await jobs.drain()
        assert (await service.cancel_handoff(tenant, second["id"]))["state"] == "stop_requested"
        await jobs.drain()
        assert [reason for _, reason in adapter.nudges] == ["stop"]


async def test_a_running_dispatch_is_told_to_stop_through_its_cancel_signal(tenant, link, hub):
    runner = await make_agent(tenant, name="Runner", link=link, adapter_type="runs_http")
    started = asyncio.Event()

    async def long_run(ctx: DispatchContext) -> DispatchResult:
        await ctx.on_event("state", {"state": "working"})
        started.set()
        async with asyncio.timeout(10):
            await ctx.cancel.wait()
        return DispatchResult("cancelled")

    adapter = ScriptedAdapter(long_run, confirm_stop=False)
    with override_adapter("runs_http", adapter):
        handoff = await _create(tenant, runner)
        running = asyncio.create_task(jobs.drain())
        async with asyncio.timeout(10):
            await started.wait()
        stopped = await service.cancel_handoff(tenant, handoff["id"])
        assert stopped["state"] in ("stop_requested", "cancelled")
        await running
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "cancelled" and row["status_note"] == "Stopped."


# --- notes and agent status ----------------------------------------------------------------


@pytest.mark.parametrize("repair", ["stop", "sweep"])
async def test_repair_of_unaccepted_stop_requested_handoff(tenant, agent, repair):
    handoff = await _sent(tenant, agent)
    await service.transition(tenant, handoff["id"], "stop_requested")
    await service.db.execute(
        "UPDATE agents SET status = 'working' WHERE tenant_id = $1 AND id = $2", tenant, agent["id"]
    )
    if repair == "stop":
        assert (await service.cancel_handoff(tenant, handoff["id"]))["state"] == "cancelled"
    else:
        assert (await service.sweep_leases())["cancelled"] == 1
    row = await row_of(tenant, handoff["id"])
    assert row["accepted_at"] is None and row["status_note"] == "Withdrawn before the agent picked it up."
    assert await service.db.fetchval(
        "SELECT status FROM agents WHERE tenant_id = $1 AND id = $2", tenant, agent["id"]
    ) == "ready"


async def test_sweep_preserves_stop_requested_for_a_push_dispatch_waiting_for_confirmation(tenant):
    runner = await make_agent(tenant, name="Runner", adapter_type="runs_http")
    handoff = await _create(tenant, runner)
    await service.transition(tenant, handoff["id"], "stop_requested")
    assert (await service.cancel_handoff(tenant, handoff["id"]))["state"] == "stop_requested"
    assert (await service.sweep_leases())["cancelled"] == 0
    assert await state_of(tenant, handoff["id"]) == "stop_requested"


async def test_stale_working_lease_does_not_keep_agent_working(tenant, agent):
    handoff = await _sent(tenant, agent)
    await service.advance(tenant, handoff["id"], "working")
    await service.db.execute(
        "UPDATE handoffs SET lease_expires_at = now() WHERE tenant_id = $1 AND id = $2", tenant, handoff["id"]
    )
    await service.sync_agent_status(tenant, agent["id"])
    assert await state_of(tenant, handoff["id"]) == "working"
    assert await service.db.fetchval(
        "SELECT status FROM agents WHERE tenant_id = $1 AND id = $2", tenant, agent["id"]
    ) == "ready"


async def test_post_handoff_note_records_an_event_or_a_follow_up(tenant, agent):
    handoff = await _sent(tenant, agent)
    await service.post_handoff_note(tenant, handoff["id"], kind="approval", data={"status": "approved"})
    await service.post_handoff_note(tenant, handoff["id"], kind="heads_up", data={"text": "fyi"})
    await service.post_handoff_note(tenant, handoff["id"], kind="follow_up", data={"text": "Also the footer"})
    with pytest.raises(BadRequest):
        await service.post_handoff_note(tenant, handoff["id"], kind="state", data={"state": "done"})
    events = [(e["kind"], e["data"]) for e in await events_of(tenant, handoff["id"])][3:]  # after queued, sent, wake
    assert events[0] == ("approval", {"status": "approved"})
    assert events[1] == ("note", {"text": "fyi", "kind": "heads_up"})
    assert events[2][0] == "follow_up" and events[2][1]["text"] == "Also the footer"
    assert (await row_of(tenant, handoff["id"]))["follow_ups_pending"] == 1


async def test_approval_reads_mark_only_the_latest_visible_approval(tenant, other_tenant, agent):
    handoff_id = (await _create(tenant, agent))["id"]
    async with service.db.transaction():
        for index in range(21):
            await service.append_event(tenant, handoff_id, "approval", {"index": index})
        await service.append_event(tenant, handoff_id, "note")
        assert await service.read_approvals(other_tenant, handoff_id) == []
        assert (await row_of(tenant, handoff_id))["last_approval_read_seq"] == 0
        approvals = await service.read_approvals(tenant, handoff_id)
        assert [e["data"]["index"] for e in approvals] == list(range(1, 21))
        assert (await row_of(tenant, handoff_id))["last_approval_read_seq"] == approvals[-1]["seq"]
        assert await service.read_approvals(tenant, handoff_id) == approvals


async def test_question_takes_priority_over_other_work_for_the_same_agent(tenant, agent, status_calls):
    first, second = await _create(tenant, agent), await _create(tenant, agent)
    await service.advance(tenant, first["id"], "working")
    await service.ask(tenant, second["id"], "What next?")
    await service.sync_agent_status(tenant, agent["id"])
    assert status_calls[-1] == (agent["id"], "needs_you")
    await service.finalize(tenant, second["id"], "failed")
    assert status_calls[-1] == (agent["id"], "working")


async def test_agent_status_follows_its_handoffs(tenant, agent, status_calls):
    handoff = await _sent(tenant, agent)
    assert status_calls == []  # sent is not working
    await service.advance(tenant, handoff["id"], "accepted")
    assert status_calls == [(agent["id"], "working")]
    await service.ask(tenant, handoff["id"], "Which one?")
    assert status_calls[-1] == (agent["id"], "needs_you")
    await service.answer_handoff(tenant, handoff["id"], text="The first")
    assert status_calls[-1] == (agent["id"], "working")
    await service.finalize(tenant, handoff["id"], "done", result={"summary": "ok"})
    assert status_calls[-1] == (agent["id"], "ready")
    assert len(status_calls) == 4

    # A paused agent is left alone.
    await service.db.execute("UPDATE agents SET status = 'paused', paused_at = now() WHERE id = $1", agent["id"])
    again = await _create(tenant, agent)
    await service.transition(tenant, again["id"], "failed")
    assert len(status_calls) == 4


async def test_status_sync_tolerates_a_broken_or_missing_agents_package(tenant, agent):
    from demarly.testing import override_service

    async def broken(*args, **kwargs):
        raise RuntimeError("agents package is half-built")

    handoff = await _sent(tenant, agent)
    with override_service("demarly.features.agents.service.set_agent_status", broken):
        row = await service.advance(tenant, handoff["id"], "accepted")
    assert row["state"] == "accepted"
