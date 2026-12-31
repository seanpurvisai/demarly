"""Threads, messages, the thread stream and routing of user messages."""

from __future__ import annotations

import asyncio
from uuid import UUID, uuid4

import pytest

from demarly import jobs
from demarly.errors import BadRequest, Conflict, NotFound
from demarly.events import sse_events, subscription, thread_topic
from demarly.features.desk import fallback
from demarly.features.desk import service as desk
from demarly.features.desk.router import messages_replay
from demarly.features.handoffs import service as handoffs
from demarly.features.handoffs.tools import (
    AskArgs,
    FinishArgs,
    FinishResult,
    IdArgs,
    handoff_ask,
    handoff_finish,
    handoff_read,
)
from demarly.testing import override_service
from tests.handoffs.support import collect_frames, decode_frame, link_ctx, make_agent, messages_of, row_of


async def _say(tenant, thread, text: str) -> dict:
    message = await desk.post_user_message(tenant, thread["id"], text=text)
    await jobs.drain()
    return message


# --- threads and messages ------------------------------------------------------------------


async def test_threads_can_be_created_renamed_archived_and_listed(tenant):
    first = await desk.create_thread(tenant, title="  First  ")
    second = await desk.create_thread(tenant)
    assert first["title"] == "First" and second["title"] == ""
    assert first["last_message_seq"] == 0 and first["preview"] is None and first["open_handoffs"] == 0

    await desk.append_message(tenant, first["id"], kind="system", body="hello there")
    listed = await desk.list_threads(tenant)
    assert [t["id"] for t in listed] == [first["id"], second["id"]]  # most recently active first
    assert listed[0]["preview"] == "hello there" and listed[0]["last_message_seq"] == 1

    renamed = await desk.update_thread(tenant, second["id"], title="Second")
    assert renamed["title"] == "Second" and renamed["archived_at"] is None
    archived = await desk.update_thread(tenant, second["id"], archived=True)
    assert archived["archived_at"] is not None and archived["title"] == "Second"
    assert [t["id"] for t in await desk.list_threads(tenant)] == [first["id"]]
    assert [t["id"] for t in await desk.list_threads(tenant, archived="true")] == [second["id"]]
    assert len(await desk.list_threads(tenant, archived="all")) == 2
    restored = await desk.update_thread(tenant, second["id"], archived=False)
    assert restored["archived_at"] is None

    with pytest.raises(BadRequest):
        await desk.update_thread(tenant, second["id"], title="   ")
    with pytest.raises(NotFound):
        await desk.update_thread(tenant, uuid4(), title="x")


async def test_append_message_assigns_gapless_sequence_numbers_and_publishes(tenant, thread, hub):
    async with subscription(tenant, [thread_topic(thread["id"])]) as sub:
        first = await desk.append_message(tenant, thread["id"], kind="orchestrator", body="one", data={"a": 1})
        event = await sub.get(timeout=5)
    assert first["seq"] == 1 and first["data"] == {"a": 1} and first["author_type"] == "system"
    assert set(first) == {"id", "thread_id", "seq", "kind", "author_type", "author_id", "body", "data", "created_at"}
    assert (event.event, event.seq) == ("message", 1)
    assert event.payload["message"]["id"] == str(first["id"]) and event.payload["message"]["body"] == "one"

    # Concurrent appends from separate connections still get 2..21 with no gap and no duplicate.
    await asyncio.gather(*(desk.append_message(tenant, thread["id"], kind="system", body=f"m{i}") for i in range(20)))
    seqs = [m["seq"] for m in await desk.list_messages(tenant, thread["id"])]
    assert seqs == list(range(1, 22))
    assert [m["seq"] for m in await desk.list_messages(tenant, thread["id"], after=19)] == [20, 21]
    assert (await desk.get_thread(tenant, thread["id"]))["last_message_seq"] == 21

    # A rolled-back append does not burn a number.
    with pytest.raises(RuntimeError):
        async with desk.db.transaction():
            await desk.append_message(tenant, thread["id"], kind="system", body="never")
            raise RuntimeError("rollback")
    assert (await desk.append_message(tenant, thread["id"], kind="system", body="next"))["seq"] == 22

    with pytest.raises(BadRequest):
        await desk.append_message(tenant, thread["id"], kind="telepathy", body="x")
    with pytest.raises(NotFound):
        await desk.append_message(tenant, uuid4(), kind="system", body="x")


async def test_desk_is_tenant_isolated(tenant, other_tenant, thread):
    await desk.append_message(tenant, thread["id"], kind="system", body="ours")
    theirs = await desk.create_thread(other_tenant, title="Theirs")
    await desk.append_message(other_tenant, theirs["id"], kind="system", body="theirs")

    assert await desk.get_thread(tenant, theirs["id"]) is None
    assert [t["id"] for t in await desk.list_threads(tenant)] == [thread["id"]]
    assert await desk.list_messages(tenant, theirs["id"]) == []
    with pytest.raises(NotFound):
        await desk.append_message(tenant, theirs["id"], kind="system", body="intruder")
    with pytest.raises(NotFound):
        await desk.post_user_message(tenant, theirs["id"], text="hello")
    with pytest.raises(NotFound):
        await desk.update_thread(tenant, theirs["id"], title="Mine now")
    assert await desk.thread_summary(tenant, theirs["id"]) == ""
    assert [m["body"] for m in await messages_of(other_tenant, theirs["id"])] == ["theirs"]
    assert (await desk.get_thread(other_tenant, theirs["id"]))["title"] == "Theirs"


async def test_rest_routes_for_threads_and_messages(client, tenant, other_tenant, agent):
    created = await client.post("/api/desk/threads", json={})
    assert created.status_code == 201
    thread = created.json()
    assert thread["title"] == "" and thread["archived_at"] is None and thread["waiting_on_you"] == 0

    posted = await client.post(f"/api/desk/threads/{thread['id']}/messages", json={"text": "@Hermes write the post"})
    assert posted.status_code == 201
    message = posted.json()
    assert (message["seq"], message["kind"], message["author_type"], message["body"]) == (
        1,
        "user",
        "user",
        "@Hermes write the post",
    )
    await jobs.drain()

    got = (await client.get(f"/api/desk/threads/{thread['id']}")).json()
    assert got["title"] == "@Hermes write the post" and got["open_handoffs"] == 1 and got["last_message_seq"] == 2
    messages = (await client.get(f"/api/desk/threads/{thread['id']}/messages")).json()
    assert [m["kind"] for m in messages] == ["user", "handoff"]
    card = messages[1]
    assert card["data"]["handoff"]["state"] == "sent" and card["data"]["handoff"]["agent_name"] == "Hermes"
    assert card["data"]["handoff"]["id"] == card["data"]["handoff_id"]
    after = (await client.get(f"/api/desk/threads/{thread['id']}/messages", params={"after": 1})).json()
    assert [m["seq"] for m in after] == [2]

    renamed = await client.patch(f"/api/desk/threads/{thread['id']}", json={"title": "Launch"})
    assert renamed.json()["title"] == "Launch"
    archived = await client.patch(f"/api/desk/threads/{thread['id']}", json={"archived": True})
    assert archived.json()["archived_at"] is not None
    assert (await client.get("/api/desk/threads")).json() == []
    assert len((await client.get("/api/desk/threads", params={"archived": "all"})).json()) == 1
    refused = await client.post(f"/api/desk/threads/{thread['id']}/messages", json={"text": "hello?"})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "thread_archived"
    assert (await client.post(f"/api/desk/threads/{thread['id']}/messages", json={"text": ""})).status_code == 422

    theirs = await desk.create_thread(other_tenant, title="Theirs")
    for path in ("", "/messages", "/events"):
        assert (await client.get(f"/api/desk/threads/{theirs['id']}{path}")).status_code == 404
    assert (await client.post(f"/api/desk/threads/{theirs['id']}/messages", json={"text": "x"})).status_code == 404
    assert (await client.patch(f"/api/desk/threads/{theirs['id']}", json={"title": "x"})).status_code == 404


# --- routing: the built-in fallback --------------------------------------------------------


def test_mentions_are_matched_by_name_with_spaces_hyphens_or_underscores():
    agents = [{"name": "Hermes"}, {"name": "Mailbox demo"}, {"name": "Mailbox"}, {"name": "Grok Bot 2"}]

    def parse(text: str):
        agent, rest, mention = fallback.match_mention(text, agents)
        return (agent["name"] if agent else None, rest, mention)

    assert parse("@Hermes write the post") == ("Hermes", "write the post", "Hermes")
    assert parse("@hermes: write the post") == ("Hermes", "write the post", "hermes")
    assert parse("@Mailbox demo do it") == ("Mailbox demo", "do it", "Mailbox demo")  # longest name wins
    assert parse("@mailbox-demo, do it") == ("Mailbox demo", "do it", "mailbox-demo")
    assert parse("@mailbox_demo do it") == ("Mailbox demo", "do it", "mailbox_demo")
    assert parse("@Mailbox do it") == ("Mailbox", "do it", "Mailbox")
    assert parse("@grok-bot-2 hi") == ("Grok Bot 2", "hi", "grok-bot-2")
    assert parse("@Hermes2 hi") == (None, "hi", "Hermes2")  # not a prefix match
    assert parse("@nobody hi there") == (None, "hi there", "nobody")
    assert parse("@Hermes") == ("Hermes", "", "Hermes")
    assert parse("no mention @Hermes") == (None, "no mention @Hermes", "")
    assert fallback.title_of("\n  First line  \nsecond") == "First line"
    assert fallback.title_of("x" * 200) == "x" * 80 + "..."


async def test_a_leading_mention_creates_a_handoff_to_that_agent(tenant, thread, agent, hub):
    async with subscription(tenant, [thread_topic(thread["id"])]) as sub:
        message = await _say(tenant, thread, "@Hermes write 200 words about the launch\nMake it punchy.")
        seen = [await sub.get(timeout=5) for _ in range(5)]

    row = await handoffs.db.fetchrow("SELECT * FROM handoffs WHERE tenant_id = $1", tenant)
    assert row["agent_id"] == agent["id"] and row["thread_id"] == thread["id"]
    assert row["title"] == "write 200 words about the launch"
    assert row["brief"] == "write 200 words about the launch\nMake it punchy."
    assert row["idempotency_key"] == f"msg:{message['id']}" and row["created_by_type"] == "orchestrator"
    assert row["state"] == "sent"

    messages = await desk.list_messages(tenant, thread["id"])
    assert [(m["seq"], m["kind"]) for m in messages] == [(1, "user"), (2, "handoff")]
    card = messages[1]
    assert card["body"] == "Handed to Hermes: write 200 words about the launch"
    assert card["author_type"] == "orchestrator" and card["data"]["handoff_id"] == str(row["id"])
    assert card["data"]["handoff"]["state"] == "sent" and card["data"]["handoff"]["display_id"] == "HO-0001"

    # The stream carried both messages in order, then kept the card current with handoff updates.
    assert [(e.event, e.seq) for e in seen[:2]] == [("message", 1), ("message", 2)]
    assert seen[1].payload["message"]["data"]["handoff"]["state"] == "queued"
    assert [(e.event, e.seq) for e in seen[2:]] == [("handoff", None)] * 3
    assert [e.payload["handoff"]["state"] for e in seen[2:]] == ["queued", "sent", "sent"]
    assert seen[4].payload["handoff"]["wake"] == "none"

    # Routing the same message again (a retried job) changes nothing.
    await desk.run_routing(tenant, thread["id"], message["id"])
    assert await handoffs.db.fetchval("SELECT count(*) FROM handoffs WHERE tenant_id = $1", tenant) == 1
    assert len(await desk.list_messages(tenant, thread["id"])) == 2


async def test_unknown_mentions_and_plain_messages_get_an_orchestrator_reply(tenant, thread, agent):
    await make_agent(tenant, name="Relay", is_orchestrator=True)
    await make_agent(tenant, name="Mailbox demo")

    message = await _say(tenant, thread, "@nobody please help")
    reply = (await desk.list_messages(tenant, thread["id"]))[-1]
    assert reply["kind"] == "orchestrator" and reply["author_type"] == "orchestrator"
    assert reply["body"] == ("There is no agent called @nobody. Agents you can mention: @Hermes, @Mailbox-demo.")
    assert reply["data"] == {"reply_to": str(message["id"]), "notice": "unknown_agent"}

    await _say(tenant, thread, "Can someone summarise our Q3 numbers?")
    reply = (await desk.list_messages(tenant, thread["id"]))[-1]
    assert reply["kind"] == "orchestrator" and reply["data"]["notice"] == "no_router"
    assert reply["body"].startswith("No router is installed yet")
    assert "Start your message with @agent-name" in reply["body"] and "@Hermes" in reply["body"]

    await _say(tenant, thread, "@Hermes")
    assert (await desk.list_messages(tenant, thread["id"]))[-1]["data"]["notice"] == "empty_brief"
    await _say(tenant, thread, "@Relay what is going on?")
    assert (await desk.list_messages(tenant, thread["id"]))[-1]["data"]["notice"] == "no_router"
    assert await handoffs.db.fetchval("SELECT count(*) FROM handoffs WHERE tenant_id = $1", tenant) == 0

    # One reply per message, even when the routing job runs twice.
    before = len(await desk.list_messages(tenant, thread["id"]))
    await desk.run_routing(tenant, thread["id"], message["id"])
    assert len(await desk.list_messages(tenant, thread["id"])) == before


async def test_a_reply_in_a_thread_with_an_open_handoff_becomes_a_follow_up(tenant, thread, link, agent):
    await _say(tenant, thread, "@Hermes draft the post")
    reply = await _say(tenant, thread, "Also mention the pricing.")
    row = await handoffs.db.fetchrow("SELECT * FROM handoffs WHERE tenant_id = $1", tenant)
    assert (row["follow_up_count"], row["follow_ups_pending"]) == (1, 1)
    stored = await handoffs.db.fetchrow("SELECT * FROM handoff_follow_ups WHERE handoff_id = $1", row["id"])
    assert stored["body"] == "Also mention the pricing." and stored["message_id"] == reply["id"]
    assert [m["kind"] for m in await desk.list_messages(tenant, thread["id"])] == ["user", "handoff", "user"]

    await desk.run_routing(tenant, thread["id"], reply["id"])  # retried job: still one follow-up
    assert (await row_of(tenant, row["id"]))["follow_up_count"] == 1

    detail = await handoff_read(link_ctx(link), IdArgs(id=row["public_id"]))
    assert [(f["text"], f["new"]) for f in detail["follow_ups"]] == [("Also mention the pricing.", True)]

    # Once the handoff is finished, a plain message has nowhere to go again.
    await handoff_finish(link_ctx(link), FinishArgs(id=row["public_id"], result=FinishResult(summary="Posted.")))
    await _say(tenant, thread, "Thanks!")
    kinds = [m["kind"] for m in await desk.list_messages(tenant, thread["id"])]
    assert kinds == ["user", "handoff", "user", "result", "user", "orchestrator"]


async def test_a_reply_while_the_agent_waits_is_the_answer(tenant, thread, link, agent):
    await _say(tenant, thread, "@Hermes draft the post")
    row = await handoffs.db.fetchrow("SELECT * FROM handoffs WHERE tenant_id = $1", tenant)
    ctx = link_ctx(link)
    await handoff_ask(ctx, AskArgs(id=row["public_id"], question="Which region?"))

    reply = await _say(tenant, thread, "EU only.")
    row = await row_of(tenant, row["id"])
    assert row["state"] == "working" and row["answer"] == "EU only." and row["answer_message_id"] == reply["id"]
    assert row["follow_up_count"] == 0
    kinds = [m["kind"] for m in await desk.list_messages(tenant, thread["id"])]
    assert kinds == ["user", "handoff", "question", "user"]  # the reply is not posted a second time

    await desk.run_routing(tenant, thread["id"], reply["id"])  # retried job: not turned into a follow-up
    assert (await row_of(tenant, row["id"]))["follow_up_count"] == 0
    assert (await handoff_read(ctx, IdArgs(id=row["public_id"])))["answer"] == "EU only."

    question = (await desk.list_messages(tenant, thread["id"]))[2]
    assert question["data"]["handoff"]["question"]["answer"] == "EU only."


async def test_a_directed_reply_answers_the_named_agents_open_question_once(tenant, thread, link, agent, new_agent):
    editor = await new_agent(name="Editor", link=link)
    await _say(tenant, thread, "@Hermes draft the post")
    await _say(tenant, thread, "@Editor check the copy")
    rows = await handoffs.db.fetch("SELECT * FROM handoffs WHERE tenant_id = $1 ORDER BY number", tenant)
    assert [row["agent_id"] for row in rows] == [agent["id"], editor["id"]]
    ctx = link_ctx(link)
    for row, question in zip(rows, ("Which region?", "Which tone?"), strict=True):
        await handoff_ask(ctx, AskArgs(id=row["public_id"], question=question))

    reply = await _say(tenant, thread, "@Editor Use the short one.")
    rows = await handoffs.db.fetch("SELECT * FROM handoffs WHERE tenant_id = $1 ORDER BY number", tenant)
    assert rows[0]["state"] == "needs_input" and rows[0]["answer"] is None
    assert rows[1]["state"] == "working" and rows[1]["answer"] == "Use the short one."
    assert rows[1]["answer_message_id"] == reply["id"] and rows[1]["follow_up_count"] == 0
    await desk.run_routing(tenant, thread["id"], reply["id"])  # retried job: still once
    rows = await handoffs.db.fetch("SELECT * FROM handoffs WHERE tenant_id = $1 ORDER BY number", tenant)
    assert rows[1]["follow_up_count"] == 0
    assert await handoffs.db.fetchval("SELECT count(*) FROM handoffs WHERE tenant_id = $1", tenant) == 2
    assert await handoffs.db.fetchval("SELECT count(*) FROM handoff_follow_ups WHERE tenant_id = $1", tenant) == 0


async def test_an_unaddressed_reply_with_two_open_questions_asks_for_a_name(tenant, thread, link, agent, new_agent):
    await new_agent(name="Editor", link=link)
    await _say(tenant, thread, "@Hermes draft the post")
    await _say(tenant, thread, "@Editor check the copy")
    rows = await handoffs.db.fetch("SELECT * FROM handoffs WHERE tenant_id = $1 ORDER BY number", tenant)
    ctx = link_ctx(link)
    for row, question in zip(rows, ("Which region?", "Which tone?"), strict=True):
        await handoff_ask(ctx, AskArgs(id=row["public_id"], question=question))

    await _say(tenant, thread, "The short one.")
    rows = await handoffs.db.fetch("SELECT * FROM handoffs WHERE tenant_id = $1 ORDER BY number", tenant)
    assert [(row["state"], row["answer"]) for row in rows] == [("needs_input", None), ("needs_input", None)]
    last = (await desk.list_messages(tenant, thread["id"]))[-1]
    assert last["kind"] == "orchestrator" and last["data"]["notice"] == "choose_agent"
    assert "@agent-name" in last["body"]

    await _say(tenant, thread, "@Hermes EU only.")
    rows = await handoffs.db.fetch("SELECT * FROM handoffs WHERE tenant_id = $1 ORDER BY number", tenant)
    assert rows[0]["state"] == "working" and rows[0]["answer"] == "EU only."
    assert rows[1]["state"] == "needs_input" and rows[1]["answer"] is None


async def test_the_first_message_names_the_thread(tenant, agent):
    thread = await desk.create_thread(tenant)
    await _say(tenant, thread, "@Hermes " + "write a very long brief " * 10)
    title = (await desk.get_thread(tenant, thread["id"]))["title"]
    assert title.startswith("@Hermes write a very long brief") and title.endswith("...") and len(title) == 83
    await _say(tenant, thread, "Second message")
    assert (await desk.get_thread(tenant, thread["id"]))["title"] == title

    with pytest.raises(BadRequest):
        await desk.post_user_message(tenant, thread["id"], text="   ")
    await desk.update_thread(tenant, thread["id"], archived=True)
    with pytest.raises(Conflict):
        await desk.post_user_message(tenant, thread["id"], text="hello")


# --- routing: the hook ---------------------------------------------------------------------


async def test_an_installed_router_replaces_the_fallback(tenant, thread, agent):
    calls: list[tuple[UUID, UUID, dict]] = []

    async def route_message(tenant_id: UUID, thread_id: UUID, message: dict) -> None:
        calls.append((tenant_id, thread_id, message))
        await desk.append_message(
            tenant_id, thread_id, kind="choice", body="Who should take this?", data={"options": []}
        )

    with override_service("demarly.features.desk.routing.route_message", route_message):
        posted = await _say(tenant, thread, "@Hermes this mention is the router's business now")

    assert len(calls) == 1
    tenant_id, thread_id, message = calls[0]
    assert (tenant_id, thread_id) == (tenant, thread["id"])
    assert message["id"] == posted["id"] and message["kind"] == "user" and message["seq"] == 1
    assert message["body"] == "@Hermes this mention is the router's business now"
    assert [m["kind"] for m in await desk.list_messages(tenant, thread["id"])] == ["user", "choice"]
    assert await handoffs.db.fetchval("SELECT count(*) FROM handoffs WHERE tenant_id = $1", tenant) == 0


async def test_a_router_that_raises_tells_the_user_and_keeps_the_message(tenant, thread):
    async def broken(tenant_id, thread_id, message) -> None:
        raise RuntimeError("model timeout")

    with override_service("demarly.features.desk.routing.route_message", broken):
        posted = await _say(tenant, thread, "Do the thing")
    messages = await desk.list_messages(tenant, thread["id"])
    assert [m["kind"] for m in messages] == ["user", "system"]
    assert messages[1]["data"] == {"reply_to": str(posted["id"]), "notice": "routing_failed"}
    assert "model timeout" not in messages[1]["body"]  # no internals leak into the thread
    assert await handoffs.db.fetchval("SELECT count(*) FROM jobs WHERE kind = 'desk.route' AND status = 'done'") == 1


# --- the thread stream ---------------------------------------------------------------------


async def test_the_thread_stream_replays_messages_and_carries_handoff_updates(tenant, thread, link, agent, hub):
    await _say(tenant, thread, "@Hermes draft the post")  # messages 1 (user) and 2 (handoff)
    await desk.append_message(tenant, thread["id"], kind="system", body="three")
    row = await handoffs.db.fetchrow("SELECT * FROM handoffs WHERE tenant_id = $1", tenant)

    stream = sse_events(tenant, [thread_topic(thread["id"])], after=1, replay=messages_replay(tenant, thread["id"]))
    try:
        assert decode_frame(await stream.__anext__())["event"] == "ready"
        replayed = await collect_frames(stream, 2)
        assert [(f["id"], f["event"], f["data"]["message"]["kind"]) for f in replayed] == [
            ("2", "message", "handoff"),
            ("3", "message", "system"),
        ]
        assert replayed[0]["data"]["message"]["data"]["handoff"]["state"] == "sent"  # current, not as stored

        # The agent finishes: an unsequenced handoff update and the sequenced result message.
        await handoff_finish(link_ctx(link), FinishArgs(id=row["public_id"], result=FinishResult(summary="Posted.")))
        frames = await collect_frames(stream, 3)  # accepted, the result message, done
        updates = [f for f in frames if f["event"] == "handoff"]
        results = [f for f in frames if f["event"] == "message"]
        assert updates and all("id" not in f for f in updates)
        assert updates[-1]["data"]["handoff"]["state"] == "done"
        assert [(f["id"], f["data"]["message"]["kind"], f["data"]["message"]["body"]) for f in results] == [
            ("4", "result", "Posted.")
        ]

        renamed = await desk.update_thread(tenant, thread["id"], title="Launch")
        frame = (await collect_frames(stream, 1))[0]
        assert frame["event"] == "thread" and frame["data"]["thread"]["title"] == renamed["title"]
    finally:
        await stream.aclose()

    # Reconnecting with the last seen id replays nothing; with 0 it replays the whole thread.
    assert await messages_replay(tenant, thread["id"])(4) == []
    assert [e["seq"] for e in await messages_replay(tenant, thread["id"])(0)] == [1, 2, 3, 4]


async def test_thread_replay_catches_up_beyond_one_database_page(tenant, thread):
    await handoffs.db.execute(
        """
        INSERT INTO messages (tenant_id, thread_id, seq, kind, author_type, body)
        SELECT $1, $2, seq, 'system', 'system', 'Stored message'
        FROM generate_series(1, 1100) AS seq
        """,
        tenant,
        thread["id"],
    )
    frames = await messages_replay(tenant, thread["id"])(7)
    assert [frame["seq"] for frame in frames] == list(range(8, 1101))


async def test_a_gap_in_live_notifications_is_refilled_from_the_database(tenant, thread, hub):
    await desk.append_message(tenant, thread["id"], kind="system", body="one")
    stream = sse_events(tenant, [thread_topic(thread["id"])], after=1, replay=messages_replay(tenant, thread["id"]))
    try:
        assert decode_frame(await stream.__anext__())["event"] == "ready"
        # Message 2 is stored without its notification reaching the stream; message 3 arrives.
        await desk.db.execute(
            "UPDATE threads SET last_message_seq = 2 WHERE tenant_id = $1 AND id = $2", tenant, thread["id"]
        )
        await desk.db.execute(
            "INSERT INTO messages (tenant_id, thread_id, seq, kind, body) VALUES ($1, $2, 2, 'system', 'two')",
            tenant,
            thread["id"],
        )
        await desk.append_message(tenant, thread["id"], kind="system", body="three")
        frames = await collect_frames(stream, 2)
        assert [(f["id"], f["data"]["message"]["body"]) for f in frames] == [("2", "two"), ("3", "three")]
    finally:
        await stream.aclose()
