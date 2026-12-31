"""The MCP tools, called directly with `make_mcp_context`, against real Postgres."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from demarly import jobs
from demarly.features.desk import service as desk
from demarly.features.handoffs import service
from demarly.features.handoffs.tools import (
    AskArgs,
    DelegateArgs,
    FailArgs,
    FinishArgs,
    FinishResult,
    IdArgs,
    InboxArgs,
    ProgressArgs,
    agents_list,
    handoff_accept,
    handoff_ask,
    handoff_cancel,
    handoff_create,
    handoff_fail,
    handoff_finish,
    handoff_inbox,
    handoff_progress,
    handoff_read,
    handoff_status,
)
from demarly.mcp import registry
from demarly.mcp.registry import McpToolError
from tests.handoffs.support import events_of, link_ctx, make_agent, messages_of, row_of, state_of


async def _handoff(tenant, agent, thread=None, **kwargs) -> dict:
    kwargs.setdefault("title", "Draft the launch post")
    kwargs.setdefault("brief", "Write 200 words about the launch.")
    created = await service.create_handoff(
        tenant, agent_id=agent["id"], thread_id=thread["id"] if thread else None, **kwargs
    )
    await jobs.drain()
    return created


# --- registration --------------------------------------------------------------------------


def test_the_tools_are_registered_with_their_scopes_and_usable_descriptions():
    worker = {t.name for t in registry.list_tools(["handoffs:work"]) if t.name.startswith("handoff")}
    assert worker == {
        "handoff_inbox",
        "handoff_read",
        "handoff_accept",
        "handoff_progress",
        "handoff_ask",
        "handoff_finish",
        "handoff_fail",
    }
    delegate = {t.name for t in registry.list_tools(["handoffs:delegate"]) if t.scope == "handoffs:delegate"}
    assert delegate == {"agents_list", "handoff_create", "handoff_status", "handoff_cancel"}
    for name in worker | delegate:
        tool = registry.get_tool(name)
        assert len(tool.description) > 200, name  # enough for an agent to follow the protocol unaided
        assert tool.input_schema["type"] == "object"
    finish = registry.get_tool("handoff_finish").input_schema
    assert set(finish["required"]) == {"id", "result"}


async def test_a_link_without_the_scope_cannot_call_the_tools(tenant, link, agent):
    handoff = await _handoff(tenant, agent)
    reader = link_ctx(link, scopes=["kb:read"])
    for name, arguments in (
        ("handoff_inbox", {}),
        ("handoff_read", {"id": handoff["public_id"]}),
        ("handoff_create", {"agent": "Hermes", "title": "x", "brief": "y"}),
    ):
        with pytest.raises(McpToolError) as caught:
            await registry.call_tool(reader, name, arguments)
        assert caught.value.code == "forbidden"
    worker_only = link_ctx(link, scopes=["handoffs:work"])
    with pytest.raises(McpToolError) as caught:
        await registry.call_tool(worker_only, "agents_list", {})
    assert caught.value.code == "forbidden"


# --- the mailbox round trip ----------------------------------------------------------------


async def test_full_mailbox_round_trip_ends_with_a_result_message(tenant, link, agent, thread, status_calls):
    await desk.append_message(tenant, thread["id"], kind="user", body="Please write the launch post.")
    handoff = await _handoff(tenant, agent, thread, context={"citations": ["SRC-01-P01"]})
    ctx = link_ctx(link)
    hid = handoff["public_id"]

    # Everything goes through the registry once, the way the MCP transport calls it.
    inbox = await registry.call_tool(ctx, "handoff_inbox", {"agent": "Hermes"})
    assert inbox["cursor"] is None
    assert [(i["id"], i["agent"], i["title"], i["state"], i["kind"]) for i in inbox["items"]] == [
        (hid, "Hermes", "Draft the launch post", "sent", "new")
    ]
    assert set(inbox["items"][0]) == {"id", "agent", "title", "created_at", "state", "kind"}

    detail = await handoff_read(ctx, IdArgs(id=hid))
    assert detail["id"] == hid and detail["agent"] == "Hermes" and detail["title"] == "Draft the launch post"
    assert detail["brief"] == "Write 200 words about the launch."
    assert detail["thread_summary"] == "User: Please write the launch post."
    assert detail["citations"] == ["SRC-01-P01"]
    assert detail["state"] == "sent" and detail["answer"] is None and detail["follow_ups"] == []
    assert detail["stop_requested"] is False and detail["lease_expires_at"] is not None
    assert "handoff_accept" in detail["next"]
    assert await state_of(tenant, handoff["id"]) == "sent"  # reading is not accepting

    accepted = await handoff_accept(ctx, IdArgs(id=hid))
    assert accepted["state"] == "accepted"
    row = await row_of(tenant, handoff["id"])
    assert row["lease_expires_at"] - row["accepted_at"] == timedelta(hours=2)
    assert status_calls[-1] == (agent["id"], "working")
    assert (await handoff_accept(ctx, IdArgs(id=hid)))["state"] == "accepted"  # harmless twice
    assert (await handoff_inbox(ctx, InboxArgs()))["items"] == []  # nothing new for an accepted handoff
    active = await handoff_inbox(ctx, InboxArgs(include_active=True))
    assert [(i["id"], i["kind"]) for i in active["items"]] == [(hid, "active")]

    before = (await row_of(tenant, handoff["id"]))["lease_expires_at"]
    progress = await handoff_progress(ctx, ProgressArgs(id=hid, message="Reviewing the handoff"))
    assert progress["state"] == "working" and progress["stop_requested"] is False
    assert progress["answer"] is None and progress["follow_ups"] == []
    row = await row_of(tenant, handoff["id"])
    assert row["lease_expires_at"] >= before and row["progress_note"] == "Reviewing the handoff"

    finished = await handoff_finish(
        ctx,
        FinishArgs(
            id=hid, result=FinishResult(summary="Here is the post.", citations=["SRC-01-P01"], link="https://x")
        ),
    )
    assert finished == {"id": hid, "state": "done", "next": "Done. Check handoff_inbox for more work."}

    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "done" and row["finished_at"] is not None and row["lease_expires_at"] is None
    assert row["result"] == {"summary": "Here is the post.", "citations": ["SRC-01-P01"], "link": "https://x"}
    assert (row["cost_usd"], row["cost_status"]) == (None, "unknown")  # a mailbox agent reports no cost
    assert status_calls[-1] == (agent["id"], "ready")

    thread_messages = await desk.list_messages(tenant, thread["id"])
    assert [m["kind"] for m in thread_messages] == ["user", "handoff", "result"]
    result = thread_messages[-1]
    assert result["body"] == "Here is the post." and result["author_type"] == "agent"
    assert result["data"]["outcome"] == "done" and result["data"]["citations"] == ["SRC-01-P01"]
    assert result["data"]["handoff"]["state"] == "done"
    assert thread_messages[1]["data"]["handoff"]["state"] == "done"  # the card is current when read

    kinds = [(e["kind"], e["data"].get("state")) for e in await events_of(tenant, handoff["id"])]
    assert kinds == [
        ("state", "queued"),
        ("state", "sent"),
        ("system", None),  # wake note
        ("state", "accepted"),
        ("state", "working"),
        ("assistant", None),
        ("state", "done"),
    ]

    # Finishing twice is harmless; nothing else can be recorded afterwards.
    assert (await handoff_finish(ctx, FinishArgs(id=hid, result=FinishResult(summary="again"))))["state"] == "done"
    assert (await row_of(tenant, handoff["id"]))["result"]["summary"] == "Here is the post."
    with pytest.raises(McpToolError) as caught:
        await handoff_progress(ctx, ProgressArgs(id=hid, message="more"))
    assert caught.value.code == "handoff_closed"
    assert (await handoff_inbox(ctx, InboxArgs(include_active=True)))["items"] == []


async def test_an_agent_that_skips_accept_is_still_recorded_correctly(tenant, link, agent):
    handoff = await _handoff(tenant, agent)
    ctx = link_ctx(link)
    done = await handoff_finish(ctx, FinishArgs(id=handoff["public_id"], result=FinishResult(summary="Quick answer")))
    assert done["state"] == "done"
    states = [e["data"]["state"] for e in await events_of(tenant, handoff["id"]) if e["kind"] == "state"]
    assert states == ["queued", "sent", "accepted", "done"]  # only the agent's own call accepted it
    assert (await row_of(tenant, handoff["id"]))["accepted_at"] is not None


async def test_fail_closes_the_handoff_with_the_agents_reason(tenant, link, agent, thread):
    handoff = await _handoff(tenant, agent, thread)
    ctx = link_ctx(link)
    await handoff_accept(ctx, IdArgs(id=handoff["public_id"]))
    failed = await handoff_fail(ctx, FailArgs(id=handoff["public_id"], error="I have no access to the CMS."))
    assert failed["state"] == "failed"
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "failed" and row["error"] == "I have no access to the CMS."
    last = (await messages_of(tenant, thread["id"]))[-1]
    assert last["kind"] == "result" and last["data"]["outcome"] == "failed"
    assert last["body"] == "I have no access to the CMS."
    assert (await handoff_fail(ctx, FailArgs(id=handoff["public_id"], error="again")))["state"] == "failed"


async def test_usage_reported_by_the_agent_is_stored_as_an_estimate(tenant, link, agent):
    handoff = await _handoff(tenant, agent)
    result = FinishResult(
        summary="ok", usage={"input_tokens": 900, "output_tokens": 120, "cost_usd": 0.0042, "model": "grok-4"}
    )
    await handoff_finish(link_ctx(link), FinishArgs(id=handoff["public_id"], result=result))
    row = await row_of(tenant, handoff["id"])
    assert row["usage"]["input_tokens"] == 900 and row["usage"]["model"] == "grok-4"
    assert row["cost_usd"] == Decimal("0.004200") and row["cost_status"] == "estimated"


# --- questions and follow-ups --------------------------------------------------------------


async def test_ask_and_answer_round_trip(tenant, link, agent, thread, status_calls):
    handoff = await _handoff(tenant, agent, thread)
    ctx = link_ctx(link)
    hid = handoff["public_id"]
    await handoff_accept(ctx, IdArgs(id=hid))

    initial = await handoff_ask(ctx, AskArgs(id=hid, question="Any preferences?"))
    asked = await handoff_ask(ctx, AskArgs(id=hid, question="What detail should I include?"))
    assert asked["question_id"] != initial["question_id"]
    assert asked["state"] == "needs_input" and asked["question_id"].startswith("q_")
    assert status_calls[-1] == (agent["id"], "needs_you")
    card = (await desk.list_messages(tenant, thread["id"]))[-1]
    assert card["kind"] == "question" and card["body"] == "What detail should I include?"
    assert card["author_type"] == "agent" and card["data"]["question_id"] == asked["question_id"]
    assert card["data"]["handoff"]["state"] == "needs_input"
    assert card["data"]["handoff"]["question"]["answer"] is None

    waiting = await handoff_read(ctx, IdArgs(id=hid))
    assert waiting["state"] == "needs_input" and waiting["answer"] is None
    assert waiting["question"] == "What detail should I include?"
    assert (await handoff_inbox(ctx, InboxArgs()))["items"] == []  # nothing to do until the user answers
    # Checking in while waiting changes nothing.
    idle = await handoff_progress(ctx, ProgressArgs(id=hid, message="Waiting"))
    assert idle["state"] == "needs_input" and idle["answer"] is None

    answered = await service.answer_handoff(tenant, handoff["id"], text="The launch date, 3 March.")
    assert answered["state"] == "working" and answered["question"]["answer"] == "The launch date, 3 March."
    assert status_calls[-1] == (agent["id"], "working")
    in_thread = (await messages_of(tenant, thread["id"]))[-1]
    assert (in_thread["kind"], in_thread["author_type"], in_thread["body"]) == (
        "user",
        "user",
        "The launch date, 3 March.",
    )
    assert in_thread["data"]["answer_to"] == asked["question_id"]

    # The agent learns about it from the inbox and receives it exactly once through progress.
    inbox = await handoff_inbox(ctx, InboxArgs(agent="Hermes"))
    assert [(i["id"], i["kind"], i["state"]) for i in inbox["items"]] == [(hid, "follow_up", "working")]
    progress = await handoff_progress(ctx, ProgressArgs(id=hid, message="Got it"))
    assert progress["answer"] == "The launch date, 3 March."
    assert (await handoff_progress(ctx, ProgressArgs(id=hid, message="Writing")))["answer"] is None
    assert (await handoff_inbox(ctx, InboxArgs()))["items"] == []
    # handoff_read keeps returning the answer to the last question.
    assert (await handoff_read(ctx, IdArgs(id=hid)))["answer"] == "The launch date, 3 March."

    with pytest.raises(Exception) as caught:
        await service.answer_handoff(tenant, handoff["id"], text="Too late")
    assert getattr(caught.value, "code", None) == "not_waiting"

    kinds = [e["kind"] for e in await events_of(tenant, handoff["id"])]
    assert "question" in kinds and "answer" in kinds


async def test_the_answer_reaches_an_agent_that_reads_instead_of_polling_progress(tenant, link, agent):
    handoff = await _handoff(tenant, agent)
    ctx = link_ctx(link)
    hid = handoff["public_id"]
    await handoff_ask(ctx, AskArgs(id=hid, question="Which region?"))  # asks straight away: implies accept
    assert await state_of(tenant, handoff["id"]) == "needs_input"
    await service.answer_handoff(tenant, handoff["id"], text="EU")
    detail = await handoff_read(ctx, IdArgs(id=hid))
    assert detail["state"] == "working" and detail["answer"] == "EU"
    assert (await row_of(tenant, handoff["id"]))["answer_delivered_at"] is not None
    assert (await handoff_progress(ctx, ProgressArgs(id=hid, message="On it")))["answer"] is None  # already delivered

    # A second question clears the old answer.
    await handoff_ask(ctx, AskArgs(id=hid, question="And which language?"))
    detail = await handoff_read(ctx, IdArgs(id=hid))
    assert detail["question"] == "And which language?" and detail["answer"] is None


async def test_follow_ups_arrive_as_inbox_items_and_are_delivered_once(tenant, link, agent, thread):
    handoff = await _handoff(tenant, agent, thread)
    ctx = link_ctx(link)
    hid = handoff["public_id"]
    await handoff_accept(ctx, IdArgs(id=hid))

    updated = await service.add_follow_up(tenant, handoff["id"], text="Also mention the pricing.", post_to_thread=True)
    assert (updated["follow_up_count"], updated["pending_follow_ups"]) == (1, 1)
    await service.add_follow_up(tenant, handoff["id"], text="Keep it under 150 words.")
    in_thread = [m for m in await messages_of(tenant, thread["id"]) if m["data"].get("follow_up")]
    assert [m["body"] for m in in_thread] == ["Also mention the pricing."]  # only the one asked to be posted

    inbox = await handoff_inbox(ctx, InboxArgs())
    assert [(i["id"], i["kind"], i["state"]) for i in inbox["items"]] == [(hid, "follow_up", "accepted")]

    progress = await handoff_progress(ctx, ProgressArgs(id=hid, message="Working"))
    assert [f["text"] for f in progress["follow_ups"]] == ["Also mention the pricing.", "Keep it under 150 words."]
    assert (await handoff_progress(ctx, ProgressArgs(id=hid, message="Still working")))["follow_ups"] == []
    assert (await handoff_inbox(ctx, InboxArgs()))["items"] == []
    assert (await row_of(tenant, handoff["id"]))["follow_ups_pending"] == 0

    await service.add_follow_up(tenant, handoff["id"], text="One more thing.")
    detail = await handoff_read(ctx, IdArgs(id=hid))
    assert [(f["text"], f["new"]) for f in detail["follow_ups"]] == [
        ("Also mention the pricing.", False),
        ("Keep it under 150 words.", False),
        ("One more thing.", True),
    ]
    assert (await handoff_read(ctx, IdArgs(id=hid)))["follow_ups"][-1]["new"] is False

    await handoff_finish(ctx, FinishArgs(id=hid, result=FinishResult(summary="Done")))
    with pytest.raises(Exception) as caught:
        await service.add_follow_up(tenant, handoff["id"], text="Too late")
    assert getattr(caught.value, "code", None) == "handoff_closed"


# --- stop ----------------------------------------------------------------------------------


async def test_the_agents_next_call_acknowledges_a_stop(tenant, link, agent, thread):
    handoff = await _handoff(tenant, agent, thread)
    ctx = link_ctx(link)
    hid = handoff["public_id"]
    await handoff_accept(ctx, IdArgs(id=hid))
    assert (await service.cancel_handoff(tenant, handoff["id"]))["state"] == "stop_requested"

    inbox = await handoff_inbox(ctx, InboxArgs())
    assert [(i["id"], i["state"], i["kind"]) for i in inbox["items"]] == [(hid, "stop_requested", "follow_up")]

    progress = await handoff_progress(ctx, ProgressArgs(id=hid, message="Halfway there"))
    assert progress["stop_requested"] is True and progress["state"] == "cancelled"
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "cancelled" and row["status_note"] == "Stopped. The agent acknowledged."

    with pytest.raises(McpToolError) as caught:
        await handoff_finish(ctx, FinishArgs(id=hid, result=FinishResult(summary="But I finished!")))
    assert caught.value.code == "handoff_closed"
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "cancelled" and row["result"] is None  # terminal states are final
    late = [e["data"] for e in await events_of(tenant, handoff["id"]) if e["kind"] == "result"]
    assert late and late[0]["late"] is True and late[0]["summary"] == "But I finished!"


async def test_finishing_after_a_stop_request_is_refused(tenant, link, agent):
    handoff = await _handoff(tenant, agent)
    ctx = link_ctx(link)
    await handoff_accept(ctx, IdArgs(id=handoff["public_id"]))
    await service.cancel_handoff(tenant, handoff["id"])
    with pytest.raises(McpToolError) as caught:
        await handoff_finish(ctx, FinishArgs(id=handoff["public_id"], result=FinishResult(summary="Done anyway")))
    assert caught.value.code == "handoff_cancelled"
    assert await state_of(tenant, handoff["id"]) == "cancelled"  # the refused call was the acknowledgement

    stopped = await _handoff(tenant, agent)
    await service.cancel_handoff(tenant, stopped["id"])
    detail = await handoff_read(ctx, IdArgs(id=stopped["public_id"]))
    assert detail["stop_requested"] is True and detail["state"] == "cancelled"


async def test_a_late_result_after_expiry_is_kept_in_the_log_only(tenant, link, agent):
    handoff = await _handoff(tenant, agent)
    ctx = link_ctx(link)
    await handoff_accept(ctx, IdArgs(id=handoff["public_id"]))
    await service.sweep_leases(service.utcnow() + timedelta(hours=3))
    assert await state_of(tenant, handoff["id"]) == "expired"
    with pytest.raises(McpToolError) as caught:
        await handoff_finish(ctx, FinishArgs(id=handoff["public_id"], result=FinishResult(summary="Sorry, late")))
    assert caught.value.code == "handoff_closed"
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "expired" and row["result"] is None
    assert [e["data"]["summary"] for e in await events_of(tenant, handoff["id"]) if e["kind"] == "result"] == [
        "Sorry, late"
    ]


# --- queue and paging ----------------------------------------------------------------------


async def test_queued_handoffs_are_not_offered_until_their_turn(tenant, link, agent):
    first = await _handoff(tenant, agent, title="First")
    second = await _handoff(tenant, agent, title="Second")
    ctx = link_ctx(link)
    assert [i["id"] for i in (await handoff_inbox(ctx, InboxArgs()))["items"]] == [first["public_id"]]
    with pytest.raises(McpToolError) as caught:
        await handoff_accept(ctx, IdArgs(id=second["public_id"]))
    assert caught.value.code == "not_ready" and "Waiting for Hermes to finish HO-0001" in caught.value.message
    assert await state_of(tenant, second["id"]) == "queued"

    await handoff_finish(ctx, FinishArgs(id=first["public_id"], result=FinishResult(summary="ok")))
    # No job has run yet: the agent asking for its inbox is enough to hand over the next one.
    assert [i["id"] for i in (await handoff_inbox(ctx, InboxArgs()))["items"]] == [second["public_id"]]
    assert await state_of(tenant, second["id"]) == "sent"


async def test_inbox_pages_twenty_at_a_time_oldest_first(tenant, link):
    busy = await make_agent(tenant, name="Busy", link=link, adapter_config={"max_active_handoffs": 30})
    created = [
        await service.create_handoff(tenant, agent_id=busy["id"], title=f"Job {i:02d}", brief="x") for i in range(23)
    ]
    await jobs.drain()
    ctx = link_ctx(link)
    first = await handoff_inbox(ctx, InboxArgs(agent="busy"))
    assert [i["title"] for i in first["items"]] == [f"Job {i:02d}" for i in range(20)]
    assert first["cursor"]
    second = await handoff_inbox(ctx, InboxArgs(agent="Busy", after=first["cursor"]))
    assert [i["id"] for i in second["items"]] == [h["public_id"] for h in created[20:]]
    assert second["cursor"] is None
    with pytest.raises(McpToolError) as caught:
        await handoff_inbox(ctx, InboxArgs(after="not-a-cursor"))
    assert caught.value.code == "invalid_cursor"


async def test_agents_sharing_a_link_filter_by_name(tenant, link, agent):
    other = await make_agent(tenant, name="Scout", link=link)
    mine = await _handoff(tenant, agent)
    theirs = await _handoff(tenant, other)
    ctx = link_ctx(link)
    assert [i["id"] for i in (await handoff_inbox(ctx, InboxArgs(agent="Hermes")))["items"]] == [mine["public_id"]]
    assert [i["agent"] for i in (await handoff_inbox(ctx, InboxArgs(agent="scout")))["items"]] == ["Scout"]
    both = await handoff_inbox(ctx, InboxArgs())
    assert {i["id"] for i in both["items"]} == {mine["public_id"], theirs["public_id"]}
    with pytest.raises(McpToolError) as caught:
        await handoff_inbox(ctx, InboxArgs(agent="Nobody"))
    assert caught.value.code == "unknown_agent" and "Hermes, Scout" in caught.value.message


# --- isolation -----------------------------------------------------------------------------


async def test_a_link_cannot_see_or_touch_another_links_handoffs(tenant, link, agent, make_link):
    handoff = await _handoff(tenant, agent)
    other_link = await make_link(label="Other link")
    await make_agent(tenant, name="Outsider", link=other_link)
    outsider = link_ctx(other_link)
    hid = handoff["public_id"]

    assert (await handoff_inbox(outsider, InboxArgs(include_active=True)))["items"] == []
    with pytest.raises(McpToolError) as caught:
        await handoff_inbox(outsider, InboxArgs(agent="Hermes"))
    assert caught.value.code == "unknown_agent"
    calls = (
        (handoff_read, IdArgs(id=hid)),
        (handoff_accept, IdArgs(id=hid)),
        (handoff_progress, ProgressArgs(id=hid, message="mine now")),
        (handoff_ask, AskArgs(id=hid, question="?")),
        (handoff_finish, FinishArgs(id=hid, result=FinishResult(summary="stolen"))),
        (handoff_fail, FailArgs(id=hid, error="sabotage")),
    )
    for tool, args in calls:
        with pytest.raises(McpToolError) as caught:
            await tool(outsider, args)
        assert caught.value.code == "not_found"
    row = await row_of(tenant, handoff["id"])
    assert row["state"] == "sent" and row["last_event_seq"] == 3  # untouched: queued, sent, wake note

    # A link with no agents behind it sees nothing either.
    empty = await make_link(label="Empty")
    assert await handoff_inbox(link_ctx(empty), InboxArgs()) == {"items": [], "cursor": None}


async def test_tools_are_tenant_isolated(tenant, other_tenant, link, agent, make_link):
    handoff = await _handoff(tenant, agent)
    their_link = await make_link(tenant_id=other_tenant, label="Their link")
    await make_agent(other_tenant, name="Hermes", link=their_link)  # same name, other workspace
    theirs = link_ctx(their_link)
    assert (await handoff_inbox(theirs, InboxArgs(agent="Hermes", include_active=True)))["items"] == []
    for tool, args in (
        (handoff_read, IdArgs(id=handoff["public_id"])),
        (handoff_accept, IdArgs(id=handoff["public_id"])),
        (handoff_finish, FinishArgs(id=handoff["public_id"], result=FinishResult(summary="x"))),
    ):
        with pytest.raises(McpToolError) as caught:
            await tool(theirs, args)
        assert caught.value.code == "not_found"
    # Even a forged context naming our link id under their tenant finds nothing.
    forged = link_ctx({**link, "tenant_id": other_tenant})
    with pytest.raises(McpToolError):
        await handoff_read(forged, IdArgs(id=handoff["public_id"]))
    with pytest.raises(McpToolError):
        await handoff_status(forged, IdArgs(id=handoff["public_id"]))
    assert await state_of(tenant, handoff["id"]) == "sent"


# --- coordinator tools ---------------------------------------------------------------------


@pytest.fixture
async def org(tenant, link, make_link):
    """Chief (behind `link`) <- Writer, Researcher; Researcher <- Intern; Stranger reports elsewhere."""
    relay = await make_agent(tenant, name="Relay", is_orchestrator=True)
    chief = await make_agent(tenant, name="Chief", link=link, reports_to=relay["id"])
    worker_link = await make_link(label="Workers")
    writer = await make_agent(tenant, name="Writer", link=worker_link, reports_to=chief["id"])
    researcher = await make_agent(tenant, name="Researcher", link=worker_link, reports_to=chief["id"])
    intern = await make_agent(tenant, name="Intern", link=worker_link, reports_to=researcher["id"])
    stranger = await make_agent(tenant, name="Stranger", link=worker_link, reports_to=relay["id"])
    agents = {a["name"]: a for a in (relay, chief, writer, researcher, intern, stranger)}

    return {"agents": agents, "worker_link": worker_link}


def test_delegate_rejects_an_overlong_brief_instead_of_cutting_it():
    brief = "a" * service.MAX_BRIEF
    assert DelegateArgs(agent="Writer", title="Draft", brief=brief).brief == brief
    with pytest.raises(ValidationError, match="at most 40000 characters"):
        DelegateArgs(agent="Writer", title="Draft", brief=brief + "!")


async def test_delegate_tools_respect_reporting_lines(tenant, link, org):
    chief = link_ctx(link, scopes=["handoffs:delegate"])
    listing = await agents_list(chief)
    assert [a["name"] for a in listing["agents"]] == ["Researcher", "Writer"]  # direct reports only
    assert listing["you"] == ["Chief"]
    assert listing["agents"][0]["id"] == org["agents"]["Researcher"]["public_id"]

    created = await handoff_create(
        chief, DelegateArgs(agent="writer", title="Write the post", brief="200 words.", idempotency_key="k1")
    )
    assert created["agent"] == "Writer" and created["state"] == "queued" and created["id"].startswith("ho_")
    again = await handoff_create(
        chief, DelegateArgs(agent="Writer", title="Write the post", brief="200 words.", idempotency_key="k1")
    )
    assert again["id"] == created["id"]
    row = await service.db.fetchrow("SELECT * FROM handoffs WHERE public_id = $1", created["id"])
    assert row["created_by_type"] == "agent" and row["created_by_id"] == org["agents"]["Chief"]["id"]
    assert row["agent_id"] == org["agents"]["Writer"]["id"]

    for forbidden in ("Intern", "Stranger", "Chief", "Relay", "Nobody"):
        with pytest.raises(McpToolError) as caught:
            await handoff_create(chief, DelegateArgs(agent=forbidden, title="x", brief="y"))
        assert caught.value.code == "forbidden_target", forbidden
        assert "Researcher, Writer" in caught.value.message
    assert await service.db.fetchval("SELECT count(*) FROM handoffs WHERE tenant_id = $1", tenant) == 1

    # The workers' link has reports of its own (Researcher <- Intern) and nothing else.
    workers = link_ctx(org["worker_link"], scopes=["handoffs:delegate", "handoffs:work"])
    assert [a["name"] for a in (await agents_list(workers))["agents"]] == ["Intern"]
    with pytest.raises(McpToolError):
        await handoff_create(workers, DelegateArgs(agent="Writer", title="x", brief="y"))


async def test_a_coordinator_follows_and_stops_only_its_own_handoffs(tenant, link, org):
    chief = link_ctx(link, scopes=["handoffs:delegate"])
    workers = link_ctx(org["worker_link"], scopes=["handoffs:delegate", "handoffs:work"])
    created = await handoff_create(chief, DelegateArgs(agent="Writer", title="Write the post", brief="200 words."))
    hid = created["id"]
    await jobs.drain()

    status = await handoff_status(chief, IdArgs(id=hid))
    assert status["state"] == "sent" and status["agent"] == "Writer" and status["result"] is None
    assert "check again later" in status["next"]

    await handoff_accept(workers, IdArgs(id=hid))
    await handoff_progress(workers, ProgressArgs(id=hid, message="Drafting"))
    assert (await handoff_status(chief, IdArgs(id=hid)))["progress"]["text"] == "Drafting"
    await handoff_finish(workers, FinishArgs(id=hid, result=FinishResult(summary="The post.")))
    status = await handoff_status(chief, IdArgs(id=hid))
    assert status["state"] == "done" and status["result"]["summary"] == "The post."

    # A handoff the user created is not the coordinator's to inspect or stop, nor is another link's.
    users = await service.create_handoff(tenant, agent_id=org["agents"]["Writer"]["id"], title="User's", brief="x")
    for tool in (handoff_status, handoff_cancel):
        with pytest.raises(McpToolError) as caught:
            await tool(chief, IdArgs(id=users["public_id"]))
        assert caught.value.code == "not_found"
        with pytest.raises(McpToolError) as caught:
            await tool(workers, IdArgs(id=hid))  # created through the chief's link, not this one
        assert caught.value.code == "not_found"

    second = await handoff_create(chief, DelegateArgs(agent="Researcher", title="Dig", brief="Find sources."))
    cancelled = await handoff_cancel(chief, IdArgs(id=second["id"]))
    assert cancelled["state"] == "cancelled"
    await jobs.drain()
    third = await handoff_create(chief, DelegateArgs(agent="Researcher", title="Dig again", brief="More."))
    await jobs.drain()
    await handoff_accept(workers, IdArgs(id=third["id"]))
    stopping = await handoff_cancel(chief, IdArgs(id=third["id"]))
    assert stopping["state"] == "stop_requested" and "may still be working" in stopping["status_note"]


async def test_a_sub_task_lands_in_the_parent_handoffs_thread(tenant, link, org, thread):
    parent = await service.create_handoff(
        tenant, agent_id=org["agents"]["Chief"]["id"], title="Plan the launch", brief="x", thread_id=thread["id"]
    )
    await jobs.drain()
    chief = link_ctx(link, scopes=["handoffs:delegate", "handoffs:work"])
    child = await handoff_create(
        chief, DelegateArgs(agent="Writer", title="Write the post", brief="y", parent=parent["public_id"])
    )
    row = await service.db.fetchrow("SELECT * FROM handoffs WHERE public_id = $1", child["id"])
    assert row["thread_id"] == thread["id"] and row["context"] == {"parent_handoff": parent["public_id"]}
    assert [m["kind"] for m in await messages_of(tenant, thread["id"])] == ["handoff", "handoff"]
    with pytest.raises(McpToolError) as caught:  # a parent it does not hold
        workers = link_ctx(org["worker_link"], scopes=["handoffs:delegate", "handoffs:work"])
        await handoff_create(workers, DelegateArgs(agent="Intern", title="x", brief="y", parent=parent["public_id"]))
    assert caught.value.code == "not_found"


async def test_delegation_needs_the_agents_package(tenant, link):
    from demarly.core import services

    original = services.available
    try:
        services.available = lambda path: False if path.endswith("list_agent_cards") else original(path)
        with pytest.raises(McpToolError) as caught:
            await agents_list(link_ctx(link))
        assert caught.value.code == "unavailable"
    finally:
        services.available = original
