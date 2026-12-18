"""Exercise the real Desk router, durable jobs, bearer auth and mailbox over HTTP."""

from demarly.scripts.smoke import (
    assert_thread_result,
    call,
    finish_mailbox,
    make_mailbox,
    mcp_client,
    post_thread,
    request,
    thread_message,
)


async def test_mailbox_round_trips_through_desk(live_api):
    http = live_api
    api = str(http.base_url)
    link, token, alpha = await make_mailbox(http, "Alpha", "Heliotrope research")
    link_b, token_b, beta = await make_mailbox(http, "Beta", "Heliotrope research")
    page = await request(
        http, "POST", "/api/knowledge/pages", json={"title": "Heliotrope", "body_md": "Heliotrope blooms in summer."}
    )
    async with mcp_client(api, link, token) as client, mcp_client(api, link_b, token_b) as other:
        assert (await call(client, "handoff_inbox"))["items"] == []
        assert (await call(other, "handoff_inbox"))["items"] == []
        thread = await post_thread(http, "Research", "/agents")
        earlier = await thread_message(http, thread, "orchestrator")
        await request(http, "POST", f"/api/desk/threads/{thread}/messages", json={"text": "@Alpha Heliotrope"})
        card = await thread_message(http, thread, "handoff")
        handoff = await request(http, "GET", f"/api/handoffs/{card['data']['handoff']['public_id']}")
        assert handoff["agent_id"] == alpha["id"]
        assert handoff["context"] == card["data"]["handoff"]["context"]
        assert "User: /agents" in handoff["context"]["thread_summary"]
        assert " ".join(earlier["body"].split()) in handoff["context"]["thread_summary"]
        records = await request(http, "GET", f"/api/knowledge/pages/{page['id']}/records")
        citation = records[0]["citation_id"]
        assert handoff["context"]["citation_titles"][citation] == "Heliotrope"
        brief = await finish_mailbox(client, handoff, "Heliotrope research complete")
        assert brief["thread_summary"] == handoff["context"]["thread_summary"]
        assert brief["citations"] == [citation]
        assert brief["citation_titles"] == handoff["context"]["citation_titles"]
        await assert_thread_result(http, thread, "Heliotrope research complete")

        ambiguous = await post_thread(http, "Choice", "Heliotrope")
        choice = await thread_message(http, ambiguous, "choice")
        assert {c["agent_id"] for c in choice["data"]["candidates"]} == {alpha["id"], beta["id"]}
        resolved = await request(
            http, "POST", f"/api/orchestrator/choices/{choice['id']}", json={"agent_id": beta["id"]}
        )
        assert resolved["handoff"]["agent_id"] == beta["id"]
        await finish_mailbox(other, resolved["handoff"], "Beta handled the choice")
        await assert_thread_result(http, ambiguous, "Beta handled the choice")
