"""A reply in a shared thread belongs to one particular piece of work."""

from asyncio import gather

import pytest

from demarly.features.desk import service as desk
from demarly.features.handoffs import service as handoffs
from demarly.features.orchestrator import service, settings

API = "/api/orchestrator"


async def send(tenant, thread, text):
    message = await desk.append_message(tenant, thread, kind="user", author_type="user", body=text)
    await service.route_message(tenant, thread, message)
    return message


async def group(tenant, create_agent, *, questions=True):
    await create_agent("Scout", "Research markets")
    await create_agent("Forge", "Manage releases")
    thread = (await desk.create_thread(tenant, title="Launch"))["id"]
    await send(tenant, thread, "@Scout @Forge prepare the launch")
    rows = await handoffs.list_handoffs(tenant, thread_id=thread)
    scout, forge = sorted(rows, key=lambda row: row["number"])
    if questions:
        await handoffs.ask(tenant, scout["id"], "Which market?")
        await handoffs.ask(tenant, forge["id"], "Which server?")
    return thread, scout, forge


async def choice_for(tenant, thread):
    (choice,) = [m for m in await desk.list_messages(tenant, thread) if m["kind"] == "choice"]
    return choice


async def test_named_answer_selects_second_question_once(db, tenant, create_agent):
    thread, scout, forge = await group(tenant, create_agent)
    message = await send(tenant, thread, "@Forge staging")
    await service.route_message(tenant, thread, message)
    rows = await handoffs.list_handoffs(tenant, thread_id=thread)
    assert len(rows) == 2
    by_id = {row["id"]: row for row in rows}
    assert by_id[scout["id"]]["state"] == "needs_input"
    assert by_id[forge["id"]]["question"]["answer"] == "staging"
    await send(tenant, thread, "Northern Europe")
    assert (await handoffs.get_handoff(tenant, scout["id"]))["question"]["answer"] == "Northern Europe"


@pytest.mark.parametrize("questions", [True, False])
async def test_ambiguous_reply_uses_only_selected_work(
    client, db, tenant, other_tenant, create_agent, questions, monkeypatch
):
    thread, scout, forge = await group(tenant, create_agent, questions=questions)
    outsider = await create_agent("Quill", "Write release notes")

    async def enable_model(_tenant):
        return settings.Config(mode="model"), "workspace"

    monkeypatch.setattr(settings, "load", enable_model)
    preview = await client.post(f"{API}/test", json={"thread_id": str(thread), "message": "Go ahead"})
    assert preview.json()["used_model"] is False
    assert preview.json()["decision"]["action"] == "clarify"
    message = await send(tenant, thread, "Go ahead")
    choice = await choice_for(tenant, thread)
    assert not choice["data"]["offer_all_agents"]
    candidates = choice["data"]["candidates"]
    assert {c["name"] for c in candidates} == {"Scout", "Forge"}
    assert all("score" not in c for c in candidates)
    if questions:
        assert {c["reason"] for c in candidates} == {"Which market?", "Which server?"}
    path = f"{API}/choices/{choice['id']}"
    for agent in ("all", outsider["id"]):
        assert (await client.post(path, json={"agent_id": agent})).status_code == 400
    payload = {"agent_id": str(forge["agent_id"])}
    results = await gather(client.post(path, json=payload), client.post(path, json=payload))
    assert sorted(r.status_code for r in results) == [200, 409]
    response = next(r.json() for r in results if r.status_code == 200)
    assert response["handoff"]["id"] == str(forge["id"])
    await service.route_message(tenant, thread, message)
    rows = await handoffs.list_handoffs(tenant, thread_id=thread)
    assert len(rows) == 2
    assert not await handoffs.list_handoffs(other_tenant, thread_id=thread)
    by_id = {row["id"]: row for row in rows}
    if questions:
        assert by_id[scout["id"]]["state"] == "needs_input"
        assert by_id[forge["id"]]["question"]["answer"] == "Go ahead"
    else:
        assert by_id[scout["id"]]["follow_up_count"] == 0
        assert by_id[forge["id"]]["follow_up_count"] == 1


@pytest.mark.parametrize(
    ("text", "answer"),
    [("@Scout or @Forge: staging", "staging"), ("Version two", "Version two")],
)
async def test_group_choice_keeps_the_other_question_open(client, db, tenant, create_agent, text, answer):
    thread, scout, forge = await group(tenant, create_agent, questions=False)
    await handoffs.ask(tenant, scout["id"], "Which version should I document?")
    await handoffs.ask(tenant, forge["id"], "Which version should I deploy?")
    await send(tenant, thread, text)
    choice = await choice_for(tenant, thread)
    assert not choice["data"]["offer_all_agents"]
    path = f"{API}/choices/{choice['id']}"
    assert (await client.post(path, json={"agent_id": "all"})).status_code == 400
    selected = await client.post(path, json={"agent_id": str(forge["agent_id"])})
    assert selected.json()["handoff"]["id"] == str(forge["id"])
    assert selected.json()["handoff"]["question"]["answer"] == answer
    assert (await handoffs.get_handoff(tenant, scout["id"]))["state"] == "needs_input"
    assert len(await handoffs.list_handoffs(tenant, thread_id=thread)) == 2


async def test_stale_choice_cannot_answer_a_new_question(client, db, tenant, create_agent):
    thread, _, forge = await group(tenant, create_agent)
    await send(tenant, thread, "Yes")
    choice = await choice_for(tenant, thread)
    await handoffs.answer_handoff(tenant, forge["id"], text="Staging")
    await handoffs.ask(tenant, forge["id"], "Deploy now?")
    result = await client.post(f"{API}/choices/{choice['id']}", json={"agent_id": str(forge["agent_id"])})
    assert result.status_code == 409
    current = await handoffs.get_handoff(tenant, forge["id"])
    assert current["state"] == "needs_input" and not current["question"]["answer"]
    assert len(await handoffs.list_handoffs(tenant, thread_id=thread)) == 2


async def test_commands_and_broadcast_do_not_answer_an_open_question(client, db, tenant, create_agent, monkeypatch):
    thread, scout, _ = await group(tenant, create_agent)
    for text in (
        "who is connected?",
        "what are the agents doing?",
        "Is Forge online?",
        "Which agents are working?",
        "What are my open handoffs?",
        "Which agents are currently online?",
        "Is Scout currently online?",
        "What are the agents doing right now?",
        "Do I have any open handoffs?",
        "Who's on the roster?",
        "Show me our roster",
        "What is the status of my handoffs?",
        "Which agents are online right now?",
        "Search the wiki for release notes",
        "Show open handoffs",
        "/status",
        "/agents",
    ):
        await send(tenant, thread, text)
        assert (await desk.list_messages(tenant, thread))[-1]["kind"] == "orchestrator", text
    assert all(row["state"] == "needs_input" for row in await handoffs.list_handoffs(tenant, thread_id=thread))

    async def enable_model(_tenant):
        return settings.Config(mode="model"), "workspace"

    monkeypatch.setattr(settings, "load", enable_model)
    await send(tenant, thread, "Ask each agent to summarize the release")
    choice = await choice_for(tenant, thread)
    assert choice["data"]["suggest_all_agents"]
    assert (await handoffs.get_handoff(tenant, scout["id"]))["state"] == "needs_input"


@pytest.mark.parametrize("text", ["Use the same template for all agents", "Don't share it with all agents"])
async def test_all_agents_as_task_content_does_not_offer_a_broadcast(client, db, tenant, create_agent, text):
    thread, scout, forge = await group(tenant, create_agent)
    await send(tenant, thread, text)
    choice = await choice_for(tenant, thread)
    assert not choice["data"]["offer_all_agents"]
    assert not choice["data"]["suggest_all_agents"]
    assert len(await handoffs.list_handoffs(tenant, thread_id=thread)) == 2
    for row in (scout, forge):
        assert (await handoffs.get_handoff(tenant, row["id"]))["state"] == "needs_input"
    assert set(choice["data"]["reply_targets"]) == {str(scout["agent_id"]), str(forge["agent_id"])}
    selected = await client.post(f"{API}/choices/{choice['id']}", json={"agent_id": str(forge["agent_id"])})
    assert selected.json()["handoff"]["question"]["answer"] == text
    assert len(await handoffs.list_handoffs(tenant, thread_id=thread)) == 2


@pytest.mark.parametrize("prefix", ["", "@Forge "])
async def test_paused_answer_stays_on_existing_handoff(client, db, tenant, create_agent, prefix):
    thread, _, forge = await group(tenant, create_agent, questions=False)
    await handoffs.ask(tenant, forge["id"], "Which server?")
    assert (await client.post(f"/api/agents/{forge['agent_id']}/pause")).status_code == 200
    await send(tenant, thread, prefix + "Staging")
    choice = await choice_for(tenant, thread)
    assert "paused" in choice["body"] and not choice["data"]["offer_all_agents"]
    result = await client.post(f"{API}/choices/{choice['id']}", json={"agent_id": str(forge["agent_id"])})
    assert result.status_code == 200
    assert result.json()["handoff"]["question"]["answer"] == "Staging"
    assert len(await handoffs.list_handoffs(tenant, thread_id=thread)) == 2


@pytest.mark.parametrize(
    "text",
    [
        "Staging, production is not working",
        "It is still working",
        "Use what is in the wiki",
        "Is it working?",
        "Is staging online?",
        "Don't share it with all agents",
        "Check the wiki for the server name and use that",
        "Check the wiki and proceed",
        "What we have in the wiki is right, use it",
    ],
)
async def test_lookup_words_in_an_answer_do_not_start_a_lookup(db, tenant, create_agent, text):
    thread, _, forge = await group(tenant, create_agent, questions=False)
    await handoffs.ask(tenant, forge["id"], "Which server?")
    await send(tenant, thread, text)
    assert (await handoffs.get_handoff(tenant, forge["id"]))["question"]["answer"] == text


async def test_unknown_mention_corrected_to_open_question(client, db, tenant, create_agent):
    thread, _, forge = await group(tenant, create_agent)
    await send(tenant, thread, "@Forg staging")
    choice = await choice_for(tenant, thread)
    result = await client.post(f"{API}/choices/{choice['id']}", json={"agent_id": str(forge["agent_id"])})
    assert result.status_code == 200
    assert result.json()["handoff"]["id"] == str(forge["id"])
    assert len(await handoffs.list_handoffs(tenant, thread_id=thread)) == 2
