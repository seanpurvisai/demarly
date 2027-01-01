"""Two workers share a source and an app, each through its own MCP link."""

import asyncio
from contextlib import AsyncExitStack

from demarly.features.connectors.fake_provider import FakeProvider
from demarly.features.connectors.provider import set_provider
from demarly.scripts.smoke import call, make_mailbox, mcp_client, post_thread, request, wait_for


async def _accept(client):
    async def assigned():
        items = (await call(client, "handoff_inbox"))["items"]
        if items:
            (item,) = items
            return item["id"]
        return None

    ref = await wait_for(assigned, "one assigned handoff")
    assert (await call(client, "handoff_accept", id=ref))["state"] == "accepted"
    return ref


async def _read_shipment(client, page_id):
    search = await call(client, "kb_search", query="JuniperShip")
    citation = next(hit["citation_id"] for hit in search["hits"] if hit["page_id"] == page_id)
    page = await call(client, "kb_read", citation=citation)
    assert "62 units" in page["records"][0]["text"]
    return citation


async def _approve_one_task(http, reader, writer, read_ref, write_ref, write_id):
    title = "Reconcile 62 JuniperShip units"
    create = {"tool": "TASKS_CREATE_TASK", "arguments": {"title": title}}

    async def matching_tasks():
        result = await call(reader, "connectors_execute", tool="TASKS_LIST_TASKS")
        return [task for task in result["data"]["tasks"] if task["title"] == title]

    denied = await reader.call_tool("connectors_execute", {**create, "handoff": read_ref})
    assert denied.is_error and denied.structured_content["error"]["code"] == "forbidden"
    proposal = await call(writer, "connectors_execute", **create, handoff=write_ref)
    assert proposal["status"] == "pending_approval"
    assert not await matching_tasks()
    (pending,) = await request(http, "GET", "/api/approvals", params={"status": "pending"})
    assert pending["public_id"] == proposal["request_id"]
    assert pending["handoff_id"] == write_id
    url = f"/api/approvals/{pending['id']}/approve"
    decisions = await asyncio.gather(http.post(url), http.post(url))
    assert sorted(response.status_code for response in decisions) == [200, 409]
    outcome = await call(writer, "connectors_result", request_id=proposal["request_id"])
    assert outcome["status"] == "executed"
    assert len(await matching_tasks()) == 1


async def test_group_shares_knowledge_but_keeps_separate_tasks_grants(live_api):
    http = live_api
    api = str(http.base_url)
    page = await request(
        http, "POST", "/api/knowledge/pages", json={"title": "JuniperShip", "body_md": "JuniperShip received 62 units."}
    )
    async with AsyncExitStack() as stack:
        # Use the stateful local Tasks provider even if the shell enables the demo catalog.
        previous = set_provider(FakeProvider())
        stack.callback(set_provider, previous)
        connection = await request(
            http,
            "POST",
            "/api/connectors/connections",
            json={"toolkit": "tasks", "return_url": str(http.base_url.join("/connectors"))},
        )
        assert connection["connection"]["status"] == "connected"
        clients = {}
        for name, mode in (("Maple", "read"), ("Oak", "read_write"), ("Willow", None)):
            link, token, _ = await make_mailbox(http, name, "Check shipments")
            if mode:
                await request(
                    http,
                    "PUT",
                    "/api/connectors/grants",
                    json={"link_id": link["id"], "resource_type": "connector", "resource_key": "tasks", "mode": mode},
                )
            clients[name] = await stack.enter_async_context(mcp_client(api, link, token))
            assert not (await call(clients[name], "handoff_inbox"))["items"]

        reader, writer = clients["Maple"], clients["Oak"]
        thread = await post_thread(http, "Shipments", "@Maple @Oak, not @Willow: Check JuniperShip")
        read_ref, write_ref = await asyncio.gather(_accept(reader), _accept(writer))
        rows = await request(http, "GET", "/api/handoffs", params={"thread_id": thread})
        assigned = sorted((row["agent_name"], row["public_id"]) for row in rows)
        assert assigned == [("Maple", read_ref), ("Oak", write_ref)]
        citations = await asyncio.gather(_read_shipment(reader, page["id"]), _read_shipment(writer, page["id"]))
        assert citations[0] == citations[1]

        by_ref = {row["public_id"]: row["id"] for row in rows}
        await _approve_one_task(http, reader, writer, read_ref, write_ref, by_ref[write_ref])
        verified = {"summary": "Verified one task", "citations": [citations[0]]}
        created = {"summary": "Created one task", "citations": [citations[1]]}
        await asyncio.gather(
            call(reader, "handoff_finish", id=read_ref, result=verified),
            call(writer, "handoff_finish", id=write_ref, result=created),
        )
        messages = await request(http, "GET", f"/api/desk/threads/{thread}/messages")
        results = [message for message in messages if message["kind"] == "result"]
        assert len(results) == 2
        assert {message["data"]["handoff_id"]: message["body"] for message in results} == {
            by_ref[read_ref]: verified["summary"],
            by_ref[write_ref]: created["summary"],
        }
        assert all(message["data"]["citations"] == [citations[0]] for message in results)
        assert not (await call(clients["Willow"], "handoff_inbox"))["items"]
