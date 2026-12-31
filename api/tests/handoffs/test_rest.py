"""REST routes, the handoff event stream and "Needs you"."""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest

from demarly import jobs
from demarly.events import handoff_topic, sse_events
from demarly.features.connectors.approvals import create_approval
from demarly.features.handoffs import needs_you, service
from demarly.features.handoffs.router import events_replay
from demarly.features.handoffs.tools import (
    IdArgs,
    InboxArgs,
    ProgressArgs,
    handoff_accept,
    handoff_inbox,
    handoff_progress,
    handoff_read,
)
from demarly.mcp.registry import McpToolError
from demarly.testing import override_service
from tests.handoffs.support import collect_frames, decode_frame, link_ctx, make_agent, messages_of, state_of


async def test_create_list_get_events_and_cancel_over_rest(client, tenant, principal, agent, thread):
    created = await client.post(
        "/api/handoffs",
        json={
            "agent_id": str(agent["id"]),
            "title": "Draft the post",
            "brief": "200 words.",
            "thread_id": thread["id"].hex,
        },
    )
    assert created.status_code == 201, created.text
    handoff = created.json()
    assert handoff["state"] == "queued" and handoff["display_id"] == "HO-0001" and handoff["open"] is True
    assert handoff["created_by_type"] == "user" and handoff["created_by_id"] == str(principal.user_id)
    assert handoff["agent_name"] == "Hermes" and handoff["thread_id"] == str(thread["id"])
    assert handoff["cost_usd"] is None and handoff["question"] is None and handoff["progress"] is None
    await jobs.drain()

    # By uuid and by public id.
    for ref in (handoff["id"], handoff["public_id"]):
        got = await client.get(f"/api/handoffs/{ref}")
        assert got.status_code == 200 and got.json()["state"] == "sent" and got.json()["wake"] == "none"
    assert (await client.get("/api/handoffs/ho_nope")).status_code == 404
    assert (await client.get(f"/api/handoffs/{uuid4()}")).status_code == 404

    other = await make_agent(tenant, name="Scout")
    second = await service.create_handoff(tenant, agent_id=other["id"], title="Elsewhere", brief="x")
    listing = (await client.get("/api/handoffs")).json()
    assert [h["title"] for h in listing] == ["Elsewhere", "Draft the post"]  # newest first
    by_state = (await client.get("/api/handoffs", params={"state": "sent"})).json()
    assert [h["id"] for h in by_state] == [handoff["id"]]
    assert len((await client.get("/api/handoffs", params={"state": "queued,sent"})).json()) == 2
    assert len((await client.get("/api/handoffs", params={"state": "open"})).json()) == 2
    assert (await client.get("/api/handoffs", params={"state": "closed"})).json() == []
    assert (await client.get("/api/handoffs", params={"state": "bogus"})).status_code == 400
    by_agent = (await client.get("/api/handoffs", params={"agent_id": str(other["id"])})).json()
    assert [h["id"] for h in by_agent] == [str(second["id"])]
    by_thread = (await client.get("/api/handoffs", params={"thread_id": str(thread["id"])})).json()
    assert [h["id"] for h in by_thread] == [handoff["id"]]

    events = (await client.get(f"/api/handoffs/{handoff['id']}/events")).json()
    assert [(e["seq"], e["kind"]) for e in events] == [(1, "state"), (2, "state"), (3, "system")]
    assert set(events[0]) == {"id", "handoff_id", "seq", "kind", "data", "created_at"}
    later = (await client.get(f"/api/handoffs/{handoff['public_id']}/events", params={"after": 2})).json()
    assert [e["seq"] for e in later] == [3]

    stopped = await client.post(f"/api/handoffs/{handoff['id']}/cancel")
    assert stopped.status_code == 200 and stopped.json()["state"] == "cancelled"
    assert stopped.json()["status_note"] == "Withdrawn before the agent picked it up."
    assert (await client.post(f"/api/handoffs/{handoff['id']}/cancel")).json() == stopped.json()
    queued = await client.post(f"/api/handoffs/{second['public_id']}/cancel")
    assert queued.json()["state"] == "cancelled"

    bad = await client.post("/api/handoffs", json={"agent_id": str(uuid4()), "title": "x"})
    assert bad.status_code == 404 and bad.json()["error"]["code"] == "not_found"
    assert (await client.post("/api/handoffs", json={"agent_id": str(agent["id"]), "title": ""})).status_code == 422


async def test_stopping_sent_mailbox_work_withdraws_it_and_rejects_late_accept(client, tenant, agent, link):
    handoff = await service.create_handoff(tenant, agent_id=agent["id"], title="Mailbox task", brief="Work")
    await jobs.drain()
    ctx = link_ctx(link, scopes=["handoffs:work"])
    ref = handoff["public_id"]
    assert [item["id"] for item in (await handoff_inbox(ctx, InboxArgs()))["items"]] == [ref]
    stopped = await client.post(f"/api/handoffs/{ref}/cancel")
    assert stopped.json()["state"] == "cancelled"
    assert (await handoff_inbox(ctx, InboxArgs()))["items"] == []
    with pytest.raises(McpToolError, match="Withdrawn before the agent picked it up") as error:
        await handoff_accept(ctx, IdArgs(id=ref))
    assert error.value.code == "handoff_cancelled"
    assert (await client.get(f"/api/agents/{agent['id']}")).json()["status"] == "ready"


async def test_answer_follow_up_and_acknowledge_over_rest(client, tenant, agent, thread):
    handoff = await service.create_handoff(tenant, agent_id=agent["id"], title="T", brief="B", thread_id=thread["id"])
    await jobs.drain()
    base = f"/api/handoffs/{handoff['id']}"

    not_waiting = await client.post(f"{base}/answer", json={"text": "EU"})
    assert not_waiting.status_code == 409 and not_waiting.json()["error"]["code"] == "not_waiting"

    followed = await client.post(f"{base}/follow-up", json={"text": "Also the footer."})
    assert followed.status_code == 200 and followed.json()["pending_follow_ups"] == 1
    assert (await messages_of(tenant, thread["id"]))[-1]["body"] == "Also the footer."

    await service.ask(tenant, handoff["id"], "Which region?")
    answered = await client.post(f"{base}/answer", json={"text": "EU"})
    assert answered.status_code == 200
    body = answered.json()
    assert (
        body["state"] == "working"
        and body["question"]["answer"] == "EU"
        and body["question"]["text"] == "Which region?"
    )
    assert (await client.post(f"{base}/answer", json={"text": ""})).status_code == 422

    early = await client.post(f"{base}/acknowledge")
    assert early.status_code == 409 and early.json()["error"]["code"] == "not_finished"
    await service.finalize(tenant, handoff["id"], "failed", error="No access.")
    acknowledged = await client.post(f"{base}/acknowledge")
    assert acknowledged.status_code == 200 and acknowledged.json()["acknowledged_at"] is not None
    closed = await client.post(f"{base}/follow-up", json={"text": "Hello?"})
    assert closed.status_code == 409 and closed.json()["error"]["code"] == "handoff_closed"


async def test_connector_approval_decision_reaches_thread_and_worker(client, tenant, agent, link, thread):
    handoff = await service.create_handoff(
        tenant, agent_id=agent["id"], title="Draft", brief="B", thread_id=thread["id"]
    )
    await jobs.drain()
    await service.advance(tenant, handoff["id"], "working")
    approval = await create_approval(
        tenant,
        kind="connector_write",
        title="Send draft",
        payload={"tool": "LOCAL_SEND"},
        link_id=link["id"],
        handoff_id=handoff["id"],
        agent_id=agent["id"],
    )
    needs = (await client.get("/api/needs-you")).json()
    assert [(item["kind"], item["title"]) for item in needs["items"]] == [("approval", "Send draft")]
    assert needs["items"][0]["thread_id"] == str(thread["id"])

    response = await client.post(f"/api/approvals/{approval['id']}/reject")
    assert response.status_code == 200 and response.json()["status"] == "rejected"
    assert (await client.get("/api/needs-you")).json()["items"] == []
    thread_messages = (await client.get(f"/api/desk/threads/{thread['id']}/messages")).json()
    card = thread_messages[-1]
    assert (card["kind"], card["body"], card["data"]["approval_id"]) == (
        "approval",
        "Approval rejected.",
        approval["id"],
    )
    assert card["data"]["handoff"]["id"] == str(handoff["id"])

    worker = link_ctx(link)
    inbox = await handoff_inbox(worker, InboxArgs())
    assert [item["kind"] for item in inbox["items"]] == ["follow_up"]
    detail = await handoff_read(worker, IdArgs(id=handoff["public_id"]))
    assert [event["data"]["status"] for event in detail["approvals"]] == ["rejected"]
    assert (await handoff_inbox(worker, InboxArgs()))["items"] == []


async def test_failed_write_warns_the_agent_in_both_handoff_views(client, tenant, agent, link):
    handoff = await service.create_handoff(tenant, agent_id=agent["id"], title="Draft", brief="Prepare a draft")
    await jobs.drain()
    await service.advance(tenant, handoff["id"], "working")
    approval = await create_approval(
        tenant,
        kind="connector_write",
        title="Send draft",
        payload={"tool": "LOCAL_SEND"},
        link_id=link["id"],
        handoff_id=handoff["id"],
        agent_id=agent["id"],
    )
    response = await client.post(f"/api/approvals/{approval['id']}/approve")
    assert response.status_code == 200 and response.json()["status"] == "failed"
    worker = link_ctx(link)
    detail = await handoff_read(worker, IdArgs(id=handoff["public_id"]))
    progress = await handoff_progress(worker, ProgressArgs(id=handoff["public_id"], message="Checking the draft"))
    for view in (detail, progress):
        [event] = view["approvals"]
        assert event["data"]["status"] == "failed"
        assert "Do not repeat the write" in event["data"]["note"]


async def test_rest_never_reaches_another_tenants_handoff(client, tenant, other_tenant):
    theirs_agent = await make_agent(other_tenant, name="Theirs")
    theirs = await service.create_handoff(other_tenant, agent_id=theirs_agent["id"], title="Secret", brief="x")
    assert (await client.get("/api/handoffs")).json() == []
    for ref in (theirs["id"], theirs["public_id"]):
        assert (await client.get(f"/api/handoffs/{ref}")).status_code == 404
        assert (await client.get(f"/api/handoffs/{ref}/events")).status_code == 404
        assert (await client.get(f"/api/handoffs/{ref}/stream")).status_code == 404
        for action in ("cancel", "acknowledge"):
            assert (await client.post(f"/api/handoffs/{ref}/{action}")).status_code == 404
        for action in ("answer", "follow-up"):
            assert (await client.post(f"/api/handoffs/{ref}/{action}", json={"text": "hi"})).status_code == 404
    made = await client.post("/api/handoffs", json={"agent_id": str(theirs_agent["id"]), "title": "x"})
    assert made.status_code == 404
    assert (await client.get("/api/needs-you")).json()["items"] == []
    assert await state_of(other_tenant, theirs["id"]) == "queued"


async def test_the_handoff_stream_replays_exactly_and_continues_live(tenant, agent, hub):
    handoff = await service.create_handoff(tenant, agent_id=agent["id"], title="T", brief="B")
    await jobs.drain()  # events 1..3: queued, sent, wake note
    await service.advance(tenant, handoff["id"], "accepted")  # 4

    stream = sse_events(tenant, [handoff_topic(handoff["id"])], after=2, replay=events_replay(tenant, handoff["id"]))
    try:
        assert decode_frame(await stream.__anext__())["event"] == "ready"
        replayed = await collect_frames(stream, 2)
        assert [(f["id"], f["event"], f["data"]["event"]["kind"]) for f in replayed] == [
            ("3", "event", "system"),
            ("4", "event", "state"),
        ]
        assert replayed[1]["data"]["event"]["data"]["state"] == "accepted"

        await service.append_event(tenant, handoff["id"], "assistant", {"text": "Working"}, announce=True)
        live = await collect_frames(stream, 2)
        sequenced = next(f for f in live if f["event"] == "event")
        snapshot = next(f for f in live if f["event"] == "handoff")
        assert sequenced["id"] == "5" and sequenced["data"]["event"]["data"] == {"text": "Working"}
        assert "id" not in snapshot and snapshot["data"]["handoff"]["id"] == str(handoff["id"])

        await service.finalize(tenant, handoff["id"], "done", result={"summary": "ok"})
        final = await collect_frames(stream, 2)
        assert {f["event"] for f in final} == {"event", "handoff"}
        assert next(f for f in final if f["event"] == "handoff")["data"]["handoff"]["state"] == "done"
    finally:
        await stream.aclose()

    # A client that already holds everything gets nothing replayed; one that holds nothing gets all.
    everything = await events_replay(tenant, handoff["id"])(0)
    assert [e["seq"] for e in everything] == [1, 2, 3, 4, 5, 6]
    assert await events_replay(tenant, handoff["id"])(6) == []


# --- needs you -----------------------------------------------------------------------------


def test_fold_puts_approvals_first_and_never_hides_them():
    t0 = service.utcnow()

    def row(kind: str, minutes: int) -> dict:
        return {"key": f"{kind}:{minutes}", "kind": kind, "created_at": t0 - timedelta(minutes=minutes)}

    rows = [row("failure", 1), row("question", 9), row("approval", 30), row("question", 2), row("approval", 5)]
    folded = needs_you.fold(rows)
    assert [r["key"] for r in folded["ordered"]] == [
        "approval:5",
        "approval:30",
        "question:2",
        "question:9",
        "failure:1",
    ]
    assert (folded["visible"], folded["hidden"]) == (5, 0)

    many = [row("approval", i) for i in range(7)] + [row("question", 1), row("failure", 1)]
    folded = needs_you.fold(many)
    assert (folded["visible"], folded["hidden"]) == (7, 2)  # every approval shows, the rest fold
    folded = needs_you.fold([row("question", i) for i in range(8)])
    assert (folded["visible"], folded["hidden"]) == (5, 3)
    assert needs_you.fold([]) == {"ordered": [], "visible": 0, "hidden": 0}
    assert needs_you.fold([{"key": "a", "kind": "approval", "created_at": "2026-01-01T00:00:00+00:00"}])["visible"] == 1


async def test_needs_you_orders_approvals_questions_then_failures(client, tenant, other_tenant, link, thread):
    t0 = service.utcnow()
    agents = [await make_agent(tenant, name=name, link=link) for name in ("Ada", "Bo", "Cy", "Di", "Ed")]

    async def started(agent, title, thread_id=None) -> dict:
        created = await service.create_handoff(
            tenant, agent_id=agent["id"], title=title, brief="x", thread_id=thread_id
        )
        await jobs.drain()
        await service.advance(tenant, created["id"], "accepted")
        return created

    old_question = await started(agents[0], "Old question", thread["id"])
    await service.ask(tenant, old_question["id"], "Which region?", now=t0 - timedelta(minutes=50))
    new_question = await started(agents[1], "New question")
    await service.ask(tenant, new_question["id"], "Which language?", now=t0 - timedelta(minutes=5))
    failed = await started(agents[2], "Failed one")
    await service.finalize(tenant, failed["id"], "failed", error="No access.", now=t0 - timedelta(minutes=40))
    expired = await started(agents[3], "Expired one")
    await service.sweep_leases(t0 + timedelta(hours=3))
    dismissed = await started(agents[4], "Dismissed one")
    await service.finalize(tenant, dismissed["id"], "failed", error="Meh.")
    await service.acknowledge(tenant, dismissed["id"])

    # Another workspace's question never shows up.
    theirs_agent = await make_agent(other_tenant, name="Theirs")
    theirs = await service.create_handoff(other_tenant, agent_id=theirs_agent["id"], title="Theirs", brief="x")
    await service.transition(other_tenant, theirs["id"], "sent")
    await service.ask(other_tenant, theirs["id"], "Secret question?")

    async def list_pending(tenant_id):
        assert tenant_id == tenant
        return [
            {
                "id": "ap-old",
                "public_id": "apr_1",
                "kind": "connector_write",
                "title": "Send email",
                "summary": "Send email via Gmail to sam@example.com",
                "status": "pending",
                "handoff_id": str(old_question["id"]),
                "agent_id": None,
                "link_label": "Mailbox link",
                "created_at": t0 - timedelta(minutes=30),
            },
            {
                "id": "ap-new",
                "public_id": "apr_2",
                "kind": "connector_request",
                "title": "Connect Slack",
                "summary": "",
                "status": "pending",
                "handoff_id": None,
                "agent_id": None,
                "link_label": "Mailbox link",
                "created_at": (t0 - timedelta(minutes=1)).isoformat(),
            },
        ]

    with override_service("demarly.features.connectors.approvals.list_pending", list_pending):
        response = await client.get("/api/needs-you")
    assert response.status_code == 200
    body = response.json()
    assert [(i["kind"], i["title"]) for i in body["items"]] == [
        ("approval", "Connect Slack"),
        ("approval", "Send email"),
        ("question", "Bo asks about HO-0002"),
        ("question", "Ada asks about HO-0001"),
        ("failure", "HO-0004 expired: Expired one"),
        ("failure", "HO-0003 failed: Failed one"),
    ]
    assert body["counts"] == {"approval": 2, "question": 2, "failure": 2, "total": 6}
    assert (body["visible"], body["hidden"]) == (5, 1)
    keys = [i["key"] for i in body["items"]]
    assert keys == [
        "approval:ap-new",
        "approval:ap-old",
        f"question:{new_question['id']}",
        f"question:{old_question['id']}",
        f"failure:{expired['id']}",
        f"failure:{failed['id']}",
    ]
    with_thread = body["items"][1]
    assert with_thread["thread_id"] == str(thread["id"]) and with_thread["handoff"]["id"] == str(old_question["id"])
    assert with_thread["approval"]["summary"] == "Send email via Gmail to sam@example.com"
    question = body["items"][2]
    assert question["detail"] == "Which language?" and question["handoff"]["state"] == "needs_input"
    assert question["agent_name"] == "Bo" and question["approval"] is None
    assert body["items"][4]["detail"].startswith("Di stopped reporting progress")

    # Answering and acknowledging take things off the list.
    await client.post(f"/api/handoffs/{new_question['id']}/answer", json={"text": "English"})
    await client.post(f"/api/handoffs/{expired['id']}/acknowledge")
    remaining = (await client.get("/api/needs-you")).json()  # no approvals package here: none listed
    assert [i["key"] for i in remaining["items"] if i["kind"] != "approval"] == [
        f"question:{old_question['id']}",
        f"failure:{failed['id']}",
    ]


async def test_needs_you_survives_a_broken_approvals_package(tenant, agent):
    async def broken(tenant_id):
        raise RuntimeError("half-built")

    handoff = await service.create_handoff(tenant, agent_id=agent["id"], title="T", brief="B")
    await service.transition(tenant, handoff["id"], "failed")
    with override_service("demarly.features.connectors.approvals.list_pending", broken):
        body = await needs_you.needs_you(tenant)
    assert [i["kind"] for i in body["items"]] == ["failure"]
