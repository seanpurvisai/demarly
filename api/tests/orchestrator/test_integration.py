from asyncio import gather, timeout
from uuid import UUID

import pytest

from demarly import secrets
from demarly.errors import NotFound
from demarly.events import subscription, thread_topic
from demarly.features.desk import fallback
from demarly.features.desk import service as desk
from demarly.features.handoffs.tools import AskArgs, InboxArgs, handoff_ask, handoff_inbox
from demarly.features.orchestrator.service import route_message
from demarly.testing import make_mcp_context

API = "/api/orchestrator"


async def test_hook_creates_context_once_under_concurrent_retry(client, db, tenant, create_agent, drain_jobs):
    agent = await create_agent("Server Ops", "Docker daemon")
    response = await client.post(
        "/api/knowledge/pages",
        json={"title": "Docker daemon", "body_md": "Docker daemon is maintained with the canonical settings."},
    )
    assert response.status_code == 201, response.text
    thread = (await client.post("/api/desk/threads", json={"title": "Infrastructure"})).json()
    thread_id = UUID(thread["id"])
    await desk.append_message(tenant, thread_id, kind="result", body="Keep the staging port.")
    response = await client.post(f"/api/desk/threads/{thread_id}/messages", json={"text": "@server-ops: Docker daemon"})
    assert response.status_code == 201, response.text
    await drain_jobs()
    message_id = UUID(response.json()["id"])
    await gather(desk.run_routing(tenant, thread_id, message_id), desk.run_routing(tenant, thread_id, message_id))

    rows = await db.fetch("SELECT * FROM handoffs WHERE tenant_id = $1 AND thread_id = $2", tenant, thread_id)
    (handoff,) = rows
    assert str(handoff["agent_id"]) == agent["id"]
    assert handoff["brief"] == "Docker daemon"
    assert handoff["idempotency_key"] == f"msg:{message_id}"
    assert "Keep the staging port" in handoff["context"]["thread_summary"]
    (citation,) = handoff["context"]["citations"]
    assert handoff["context"]["citation_titles"] == {citation: "Docker daemon"}
    assert "canonical settings" not in str(handoff["context"])
    messages = await desk.list_messages(tenant, thread_id)
    (reply,) = [row for row in messages if row["data"].get("reply_to") == str(message_id)]
    assert reply["kind"] == "orchestrator"
    assert reply["body"].startswith("Sent to Server Ops ")
    assert reply["data"]["handoff"]["id"] == handoff["id"]
    (activity,) = await db.fetch(
        "SELECT details FROM activity_log WHERE tenant_id = $1 AND action = 'orchestrator.routed'", tenant
    )
    assert activity["details"] == {"decision": "delegate", "reason": "mention"}


async def test_follow_up_and_mention_override_use_the_right_handoff(client, db, tenant, create_agent):
    first = await create_agent("Server Ops", "Docker daemon")
    second = await create_agent("Editor", "Newsletter copy")
    thread = await desk.create_thread(tenant, title="Infrastructure")
    thread_id = thread["id"]
    for text in ["@server ops: Docker daemon", "Use the staging port", "@editor Shorten this.", "/status", "/agents"]:
        message = await desk.append_message(tenant, thread_id, kind="user", author_type="user", body=text)
        await route_message(tenant, thread_id, message)
        await route_message(tenant, thread_id, message)
    rows = await db.fetch(
        "SELECT agent_id, follow_up_count FROM handoffs WHERE tenant_id = $1 AND thread_id = $2 ORDER BY number",
        tenant,
        thread_id,
    )
    assert [(str(row["agent_id"]), row["follow_up_count"]) for row in rows] == [(first["id"], 1), (second["id"], 0)]
    replies = [row for row in await desk.list_messages(tenant, thread_id) if row["kind"] == "orchestrator"]
    assert len(replies) == 5
    assert "Added your reply to Server Ops" in replies[1]["body"]
    assert "In flight" in replies[3]["body"] and "Needs you" in replies[3]["body"]
    assert "Server Ops" in replies[4]["body"] and "Editor" in replies[4]["body"]
    assert replies[3]["data"]["citations"] == []


async def test_retry_preserves_legacy_handoff_and_answers_the_open_question(db, tenant, create_agent):
    agent = await create_agent("Server Ops", "Docker daemon")
    thread = await desk.create_thread(tenant, title="Infrastructure")
    thread_id = thread["id"]
    first = await desk.append_message(tenant, thread_id, kind="user", body="@server-ops Check Docker")
    await fallback.route_message(tenant, thread_id, first)
    await route_message(tenant, thread_id, first)
    (handoff,) = await db.fetch("SELECT * FROM handoffs WHERE tenant_id = $1", tenant)
    assert handoff["follow_up_count"] == 0

    ctx = make_mcp_context(tenant, link_id=UUID(agent["link_id"]), scopes=["handoffs:work"])
    await handoff_ask(ctx, AskArgs(id=handoff["public_id"], question="Staging or production?"))
    reply = await desk.append_message(tenant, thread_id, kind="user", body="Staging only")
    await route_message(tenant, thread_id, reply)
    await route_message(tenant, thread_id, reply)
    (updated,) = await db.fetch("SELECT * FROM handoffs WHERE tenant_id = $1", tenant)
    assert updated["state"] == "working"
    assert updated["answer"] == "Staging only" and updated["answer_message_id"] == reply["id"]
    assert updated["follow_up_count"] == 0


async def test_choice_is_atomic_and_tenant_scoped(client, db, tenant, other_tenant, create_agent):
    first = await create_agent("Server Ops", "Docker daemon")
    second = await create_agent("Editor", "Newsletter copy")
    foreign_agent = await db.fetchval(
        "INSERT INTO agents (tenant_id, public_id, name, status) VALUES ($1, 'agt_foreign', 'Foreign', 'ready') "
        "RETURNING id",
        other_tenant,
    )
    foreign_thread = await desk.create_thread(other_tenant, title="Foreign")
    foreign_choice = await desk.append_message(
        other_tenant,
        foreign_thread["id"],
        kind="choice",
        author_type="orchestrator",
        body="Choose",
    )
    thread = await desk.create_thread(tenant, title="Choice")
    message = await desk.append_message(tenant, thread["id"], kind="user", author_type="user", body="Handle this")
    await gather(route_message(tenant, thread["id"], message), route_message(tenant, thread["id"], message))
    (choice,) = [row for row in await desk.list_messages(tenant, thread["id"]) if row["kind"] == "choice"]
    assert choice["data"]["offer_all_agents"] is True and choice["data"]["suggest_all_agents"] is False
    assert {item["agent_id"] for item in choice["data"]["candidates"]} == {first["id"], second["id"]}
    assert set(choice["data"]["candidates"][0]) == {"agent_id", "name", "title", "where", "score", "reason"}
    route = f"{API}/choices/{choice['id']}"
    assert (await client.post(route, json={"agent_id": str(foreign_agent)})).status_code == 404
    assert (
        await client.post(f"{API}/choices/{foreign_choice['id']}", json={"agent_id": first["id"]})
    ).status_code == 404
    assert (await client.post(f"{API}/choices/{foreign_choice['id']}", json={"agent_id": "all"})).status_code == 404
    assert (
        await client.post(f"{API}/test", json={"message": "Whatever", "thread_id": str(foreign_thread["id"])})
    ).status_code == 404
    result = await client.post(f"{API}/test", json={"message": "@Foreign do this"})
    assert result.json()["decision"]["action"] == "clarify"
    with pytest.raises(NotFound):
        await route_message(other_tenant, thread["id"], message)
    async with subscription(tenant, [thread_topic(thread["id"])]) as sub:
        results = await gather(
            client.post(route, json={"agent_id": first["id"]}),
            client.post(route, json={"agent_id": second["id"]}),
        )
        async with timeout(3):
            while True:
                event = await sub.get()
                snapshot = event.payload.get("message", {})
                if snapshot.get("id") == str(choice["id"]):
                    break
        assert event.event == "message" and event.seq is None
        assert snapshot["data"]["resolved"]["agent_id"] in {first["id"], second["id"]}
    assert sorted(response.status_code for response in results) == [200, 409]
    success = next(response.json()["handoff"] for response in results if response.status_code == 200)
    assert (await client.get(f"/api/handoffs/{success['id']}")).json() == success
    updated = await desk.get_message(tenant, choice["id"])
    assert updated["data"]["resolved"] == {
        "agent_id": success["agent_id"],
        "agent_name": success["agent_name"],
        "handoff_id": success["public_id"],
    }
    assert updated["data"]["handoff_id"] == success["id"]
    assert await db.fetchval("SELECT count(*) FROM handoffs WHERE tenant_id = $1", tenant) == 1
    assert await db.fetchval("SELECT count(*) FROM handoffs WHERE tenant_id = $1", other_tenant) == 0


async def test_multi_mention_strips_addresses_and_creates_one_desk_card_per_agent(
    client, db, tenant, create_agent, drain_jobs
):
    grok = await create_agent("Grok Bot", "")
    dot = await create_agent("Dot", "")
    await create_agent("Hermes", "")
    thread = await desk.create_thread(tenant, title="Two recipients")
    response = await client.post(
        f"/api/desk/threads/{thread['id']}/messages",
        json={"text": "@Grok-Bot @Dot What do you know @Grok Bot about Alex Example in one sentence?"},
    )
    assert response.status_code == 201, response.text
    await drain_jobs()
    await desk.run_routing(tenant, thread["id"], UUID(response.json()["id"]))
    rows = await db.fetch("SELECT * FROM handoffs WHERE tenant_id = $1 AND thread_id = $2", tenant, thread["id"])
    assert len(rows) == 2
    assert {str(row["agent_id"]) for row in rows} == {grok["id"], dot["id"]}
    assert {row["brief"] for row in rows} == {"What do you know about Alex Example in one sentence?"}
    cards = [row for row in await desk.list_messages(tenant, thread["id"]) if row["kind"] == "handoff"]
    assert {row["data"]["handoff_id"] for row in cards} == {str(row["id"]) for row in rows}


@pytest.mark.parametrize("address", ["@all Report one fact", "@EVERYONE Report one fact", None])
async def test_broadcast_mentions_and_choice_target_only_connected_workers(
    client, db, tenant, other_tenant, create_agent, address
):
    grok = await create_agent("Grok Bot", "")
    dot = await create_agent("Dot", "", ready=False)  # The active link still has an inbox.
    paused = await create_agent("Paused", "")
    await client.post(f"/api/agents/{paused['id']}/pause")
    disabled = await create_agent("Disabled", "")
    await client.patch(f"/api/links/{disabled['link_id']}", json={"status": "disabled"})
    await db.execute(
        """
        WITH foreign_link AS (
            INSERT INTO agent_links (tenant_id, public_id, kind, label, status)
            VALUES ($1, 'lnk_broadcast_foreign', 'custom', 'Foreign', 'active') RETURNING id
        )
        INSERT INTO agents (tenant_id, public_id, name, status, link_id)
        SELECT $1, 'agt_broadcast_foreign', 'Foreign', 'ready', id FROM foreign_link
        """,
        other_tenant,
    )
    thread = await desk.create_thread(tenant, title="Broadcast")
    message = await desk.append_message(
        tenant,
        thread["id"],
        kind="user",
        body=address or "Send a message to each agent asking them what they know about Alex Example in one sentence",
    )
    await route_message(tenant, thread["id"], message)
    if address is None:
        assert await db.fetchval("SELECT count(*) FROM handoffs WHERE tenant_id = $1", tenant) == 0
        choice = (await desk.list_messages(tenant, thread["id"]))[-1]
        assert choice["kind"] == "choice"
        assert choice["data"]["offer_all_agents"] is True and choice["data"]["suggest_all_agents"] is True
        route = f"{API}/choices/{choice['id']}"
        results = await gather(*(client.post(route, json={"agent_id": "all"}) for _ in range(2)))
        assert sorted(result.status_code for result in results) == [200, 409]
        result = next(result.json() for result in results if result.status_code == 200)
        assert {item["agent_id"] for item in result["handoffs"]} == {grok["id"], dot["id"]}
        resolved = await desk.get_message(tenant, choice["id"])
        assert resolved["data"]["resolved"]["agent_name"] == "All agents"
    rows = await db.fetch("SELECT agent_id, brief FROM handoffs WHERE tenant_id = $1", tenant)
    assert len(rows) == 2
    assert {str(row["agent_id"]) for row in rows} == {grok["id"], dot["id"]}
    brief = "Report one fact" if address else "Say what you know about Alex Example in one sentence"
    assert {row["brief"] for row in rows} == {brief}
    assert await db.fetchval("SELECT count(*) FROM handoffs WHERE tenant_id = $1", other_tenant) == 0


async def _inbox(tenant, agent):
    ctx = make_mcp_context(tenant, link_id=UUID(agent["link_id"]), scopes=["handoffs:work"])
    return (await handoff_inbox(ctx, InboxArgs()))["items"]


@pytest.mark.parametrize(
    ("text", "recipients", "brief"),
    [
        ("Ask @Research, not @Design, to check the timetable", {"Research"}, "check the timetable"),
        ("@all except @Design: report one fact", {"Research", "Ops"}, "report one fact"),
        ("@all except @Research+@Design: report one fact", {"Ops"}, "report one fact"),
        ("@all except @Research /@Design: report one fact", {"Ops"}, "report one fact"),
        ("@Research /@Design/brief.md needs a summary", {"Research"}, "/@Design/brief.md needs a summary"),
        ("@Research @Ops @research do not publish the draft", {"Research", "Ops"}, "do not publish the draft"),
    ],
)
async def test_exclusions_match_the_preview_and_never_reach_the_inbox(
    client, db, tenant, create_agent, drain_jobs, text, recipients, brief
):
    agents = {name: await create_agent(name, "") for name in ("Research", "Design", "Ops")}
    expected = {agents[name]["id"] for name in recipients}
    preview = (await client.post(f"{API}/test", json={"message": text})).json()["decision"]
    assert preview["action"] == "delegate" and preview["brief"] == brief
    assert set(preview["agent_ids"] or [preview["agent_id"]]) == expected
    assert await db.fetchval("SELECT count(*) FROM handoffs WHERE tenant_id = $1", tenant) == 0

    thread = await desk.create_thread(tenant, title="Exclusions")
    response = await client.post(f"/api/desk/threads/{thread['id']}/messages", json={"text": text})
    assert response.status_code == 201, response.text
    await drain_jobs()
    rows = await db.fetch("SELECT agent_id, brief FROM handoffs WHERE tenant_id = $1", tenant)
    assert len(rows) == len(expected) and {str(row["agent_id"]) for row in rows} == expected
    assert {row["brief"] for row in rows} == {brief}
    for name, agent in agents.items():
        assert len(await _inbox(tenant, agent)) == (name in recipients), name


@pytest.mark.parametrize(
    ("address", "allowed"),
    [
        ('Ask @Research, not "@Design", to check the timetable', "Research"),
        ('Ask @Research, not "@Design" or "@Ops", to check the timetable', "Research"),
        ('Ask @Research, not "@Design", "@Ops", to check the timetable', "Research"),
        ("@all except:\n- [x] @Research\n- [x] @Design\n\nReport one fact", "Ops"),
        ("@all except:\n- @Research (offline)\n- @Design\n\nReport one fact", "Ops"),
        ("Ask everyone except:\n- @Research (offline)\n- @Design\n\nReport one fact", "Ops"),
    ],
)
async def test_formatted_exclusion_choices_keep_work_out_of_other_inboxes(
    client, db, tenant, create_agent, drain_jobs, address, allowed
):
    agents = {name: await create_agent(name, "") for name in ("Design", "Research", "Ops")}
    thread = await desk.create_thread(tenant, title="Formatted exclusions")
    message = await desk.append_message(tenant, thread["id"], kind="user", body=address)
    await route_message(tenant, thread["id"], message)
    choice = (await desk.list_messages(tenant, thread["id"]))[-1]
    assert choice["kind"] == "choice" and not choice["data"]["offer_all_agents"]
    assert [item["name"] for item in choice["data"]["candidates"]] == [allowed]
    path = f"{API}/choices/{choice['id']}"
    for forbidden in ["all", *(agent["id"] for name, agent in agents.items() if name != allowed)]:
        assert (await client.post(path, json={"agent_id": forbidden})).status_code == 400
    assert (await client.post(path, json={"agent_id": agents[allowed]["id"]})).status_code == 200
    await drain_jobs()
    for name, agent in agents.items():
        assert len(await _inbox(tenant, agent)) == (name == allowed), name


@pytest.mark.parametrize(
    "address",
    [
        "@all report one fact except Desgin",
        "@all except @Research, Desgin to report",
        "@all except @Research & Desgin report",
        "@all report one fact other than Desgin",
        "@all report except Desgin please",
        "@all everyone but Desgin to report",
        "Send a message to each agent except Desgin to request notes",
        "Ask all agents except Desgin to report one fact",
        "@all except @Research and Desgin to report one fact",
    ],
)
async def test_misspelled_group_exclusions_cannot_broadcast(client, tenant, create_agent, drain_jobs, address):
    agents = [await create_agent(name, "") for name in ("Design", "Research", "Ops")]
    thread = await desk.create_thread(tenant, title="Unmatched name")
    message = await desk.append_message(tenant, thread["id"], kind="user", body=address)
    await route_message(tenant, thread["id"], message)
    choice = (await desk.list_messages(tenant, thread["id"]))[-1]
    assert choice["kind"] == "choice" and not choice["data"]["offer_all_agents"]
    assert (await client.post(f"{API}/choices/{choice['id']}", json={"agent_id": "all"})).status_code == 400
    await drain_jobs()
    for agent in agents:
        assert not await _inbox(tenant, agent)


@pytest.mark.parametrize("pause_target", [False, True])
async def test_choice_after_an_exclusion_cannot_reach_the_excluded_agent(
    client, db, tenant, create_agent, pause_target
):
    research = await create_agent("Research", "")
    design = await create_agent("Design", "")
    text = "Do not ask @Design to check the timetable"
    if pause_target:
        await client.post(f"/api/agents/{research['id']}/pause")
        text = "Ask @Research, not @Design, to check the timetable"
    thread = await desk.create_thread(tenant, title="Ask first")
    message = await desk.append_message(tenant, thread["id"], kind="user", body=text)
    await route_message(tenant, thread["id"], message)
    assert await db.fetchval("SELECT count(*) FROM handoffs WHERE tenant_id = $1", tenant) == 0
    choice = (await desk.list_messages(tenant, thread["id"]))[-1]
    assert choice["kind"] == "choice"
    assert [item["agent_id"] for item in choice["data"]["candidates"]] == [research["id"]]
    assert choice["data"]["offer_all_agents"] is False and choice["data"]["suggest_all_agents"] is False
    if not pause_target:
        assert choice["body"] == "Which agent should take this?"
    route = f"{API}/choices/{choice['id']}"
    for refused in ("all", design["id"]):
        assert (await client.post(route, json={"agent_id": refused})).status_code == 400
    assert (await client.post(route, json={"agent_id": research["id"]})).status_code == 200
    rows = await db.fetch("SELECT agent_id FROM handoffs WHERE tenant_id = $1", tenant)
    assert [str(row["agent_id"]) for row in rows] == [research["id"]]
    assert await _inbox(tenant, design) == []


@pytest.mark.parametrize("status", ["paused", "offline"])
async def test_unavailable_agent_requires_confirmation(client, db, tenant, create_agent, status):
    agent = await create_agent("Hermes", "Server operations", ready=status != "offline")
    if status == "paused":
        assert (await client.post(f"/api/agents/{agent['id']}/pause")).status_code == 200
    thread = await desk.create_thread(tenant, title="Unavailable agent")
    message = await desk.append_message(tenant, thread["id"], kind="user", body="@Hermes Rotate logs.")
    await route_message(tenant, thread["id"], message)
    assert await db.fetchval("SELECT count(*) FROM handoffs WHERE tenant_id = $1", tenant) == 0
    choice = (await desk.list_messages(tenant, thread["id"]))[-1]
    assert choice["kind"] == "choice" and status in choice["body"]
    response = await client.post(f"{API}/choices/{choice['id']}", json={"agent_id": agent["id"]})
    assert response.status_code == 200, response.text
    assert response.json()["handoff"]["agent_id"] == agent["id"]


async def test_kb_answer_uses_retrieved_citations_and_dry_run_is_read_only(client, db, tenant):
    page = await client.post(
        "/api/knowledge/pages",
        json={"title": "Refund policy", "body_md": "The refund policy allows requests within 30 days."},
    )
    assert page.status_code == 201, page.text
    dry = await client.post(f"{API}/test", json={"message": "/kb refund policy"})
    assert dry.status_code == 200 and dry.json()["decision"]["action"] == "answer"
    assert dry.json()["used_model"] is False
    for table in ("messages", "handoffs", "agents", "usage_events"):
        assert await db.fetchval(f"SELECT count(*) FROM {table} WHERE tenant_id = $1", tenant) == 0
    thread = await desk.create_thread(tenant, title="Knowledge lookup")
    for text in ["/ask refund policy", "search the knowledge base for the refund policy"]:
        message = await desk.append_message(tenant, thread["id"], kind="user", body=text)
        await route_message(tenant, thread["id"], message)
        reply = (await desk.list_messages(tenant, thread["id"]))[-1]
        assert reply["kind"] == "orchestrator"
        (citation,) = reply["data"]["citations"]
        assert citation in reply["body"] and "30 days" in reply["body"]


async def test_settings_round_trip_never_returns_key(client, db, tenant, other_tenant):
    route = f"{API}/settings"
    initial = (await client.get(route)).json()
    assert initial == {"mode": "rules", "model": None, "confidence_threshold": 0.6, "source": "none"}
    bad = await client.put(route, json={"mode": "model", "base_url": "http://192.168.1.4", "model": "fake"})
    assert bad.status_code == 400
    local_key = "test-key-for-fake-model"
    response = await client.put(
        route,
        json={
            "mode": "model",
            "base_url": "http://127.0.0.1:9200/v1",
            "model": "fake",
            "api_key": local_key,
            "confidence_threshold": 0.72,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "mode": "model",
        "model": {"base_url": "http://127.0.0.1:9200/v1", "model": "fake", "has_key": True},
        "confidence_threshold": 0.72,
        "source": "workspace",
    }
    assert local_key not in response.text
    assert (await client.get(route)).json() == response.json()
    assert local_key in await secrets.get_secret(tenant, "orchestrator/settings")
    assert await secrets.get_secret(other_tenant, "orchestrator/settings") is None
    row = await db.fetchrow("SELECT ciphertext, hint FROM secrets WHERE tenant_id = $1", tenant)
    assert local_key not in row["ciphertext"] and row["hint"] != local_key[-4:]
    preserved = await client.put(route, json={"mode": "model", "confidence_threshold": 0.75})
    assert preserved.json()["model"]["has_key"] is True
    cleared = await client.put(route, json={"mode": "model", "api_key": None})
    assert cleared.json()["model"]["has_key"] is False
    rules = await client.put(route, json={"mode": "rules"})
    assert rules.json() == {"mode": "rules", "model": None, "confidence_threshold": 0.75, "source": "workspace"}
