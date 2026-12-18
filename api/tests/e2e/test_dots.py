"""Exercise Dot MCP Events through real OAuth, MCP SDK sessions and Postgres jobs."""

import asyncio
import base64
import hmac
import json
from datetime import datetime
from typing import Any
from uuid import UUID

import httpx
import pytest
from mcp import Client
from mcp.shared.exceptions import MCPError
from mcp_types import Request
from pydantic import TypeAdapter

from demarly import net
from demarly.core.links import create_link, get_link
from demarly.features.agents.schemas import AgentCreate
from demarly.features.agents.service import create_agent
from demarly.features.dots.service import EVENT
from demarly.scripts.smoke import call, mcp_client, request
from tests.e2e.conftest import WEB_ORIGIN
from tests.oauth.conftest import Flow, OAuthServer

CALLBACK = "https://receiver.example/mcp-events"
KEY = b"synthetic-key-used-by-the-dot-receiver"
SIGNING_SECRET = "whsec_" + base64.b64encode(KEY).decode()
RESULT = TypeAdapter(dict[str, Any])


@pytest.fixture
def receiver(monkeypatch):
    events: asyncio.Queue[tuple[dict, str]] = asyncio.Queue()
    challenges: list[str] = []
    safe_client = net.safe_client

    async def resolve(host: str, port: int) -> list[str]:
        assert (host, port) == ("receiver.example", 443)
        return ["93.184.216.34"]

    def receive(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "93.184.216.34"
        assert req.headers["host"] == "receiver.example"
        assert req.extensions["sni_hostname"] == "receiver.example"
        timestamp = req.headers["webhook-timestamp"]
        event_id = req.headers["webhook-id"]
        signed = f"{event_id}.{timestamp}.".encode() + req.content
        signature = base64.b64encode(hmac.digest(KEY, signed, "sha256")).decode()
        assert req.headers["webhook-signature"] == f"v1,{signature}"
        subscription_id = req.headers["X-MCP-Subscription-Id"]
        body = json.loads(req.content)
        if body.get("type") == "verification":
            challenges.append(subscription_id)
            value = body["challenge"] if req.url.path == "/mcp-events" else "incorrect"
            return httpx.Response(200, json={"challenge": value})
        assert event_id == body["eventId"]
        events.put_nowait((body, subscription_id))
        return httpx.Response(202)

    def client(**kwargs):
        assert kwargs["allow_local"] is False
        return safe_client(**kwargs, resolver=resolve, transport=httpx.MockTransport(receive))

    monkeypatch.setattr(net, "safe_client", client)
    return events, challenges


@pytest.fixture
async def dot(live_api, principal, monkeypatch):
    monkeypatch.setattr("tests.oauth.conftest.WEB", WEB_ORIGIN)
    link = await create_link(
        principal.tenant_id, kind="chatgpt", label="Dot plugin", auth_mode="oauth", scopes=["handoffs:work"]
    )
    agent = await create_agent(principal, AgentCreate(name="Research Dot", link_id=link["id"], adapter_type="mailbox"))
    assert agent.status == "offline"
    return await oauth_on(live_api, link), agent


async def oauth_on(live_api, link):
    flow = Flow(OAuthServer(app=None, base=str(live_api.base_url).rstrip("/")), link)
    await flow.register()
    await flow.authorize(scope="handoffs:work")
    await flow.approve()
    assert (await flow.exchange()).status_code == 200
    return flow


async def rpc(client: Client, method: str, **params: Any) -> dict:
    message = Request[dict[str, Any], str](method=method, params=params)
    return await client.session.send_request(message, RESULT)


def subscription(agent: str, url: str = CALLBACK) -> dict:
    return {
        "name": EVENT,
        "arguments": {"agent": agent},
        "delivery": {"mode": "webhook", "url": url, "secret": SIGNING_SECRET},
    }


async def assign(http: httpx.AsyncClient, agent_id) -> dict:
    return await request(
        http,
        "POST",
        "/api/handoffs",
        json={"agent_id": str(agent_id), "title": "Private title", "brief": "Private brief"},
    )


async def test_dot_wakes_for_its_assignment_and_can_poll_after_unsubscribe(live_api, dot, receiver, db):
    flow, agent = dot
    events, challenges = receiver
    params = subscription(agent.public_id)
    # An offline agent's existing queued work is dispatched as soon as its subscription is verified.
    assigned = await assign(live_api, agent.id)
    assert assigned["state"] == "queued"
    async with mcp_client(str(live_api.base_url), flow.link, flow.tokens["access_token"]) as client:
        assert (await rpc(client, "server/discover"))["capabilities"]["events"] == {}
        catalog = await rpc(client, "events/list")
        assert [event["name"] for event in catalog["events"]] == [EVENT]
        subscribed = await rpc(client, "events/subscribe", **params)
        assert subscribed["cursor"] is None and subscribed["refreshBefore"]
        event, subscription_id = await asyncio.wait_for(events.get(), 5)
        assert challenges == [subscribed["id"]] == [subscription_id]
        assert event["name"] == EVENT and event["cursor"] is None
        handoff = assigned["public_id"]
        assert event["data"] == {"agent": agent.public_id, "handoff": handoff}
        assert set(event) == {"eventId", "name", "timestamp", "data", "cursor"}

        assert (await flow.refresh()).status_code == 200
        async with mcp_client(str(live_api.base_url), flow.link, flow.tokens["access_token"]) as refreshed:
            assert (await rpc(refreshed, "events/subscribe", **params, ttlMs=3_600_000))["id"] == subscribed["id"]
            assert challenges == [subscription_id]
            assert await call(refreshed, "handoff_inbox", agent=agent.public_id)
            assert (await call(refreshed, "handoff_read", id=handoff))["brief"] == "Private brief"
            await call(refreshed, "handoff_accept", id=handoff)
            await call(refreshed, "handoff_finish", id=handoff, result={"summary": "Completed"})
            del params["delivery"]["secret"]
            for _ in range(2):
                assert (await rpc(refreshed, "events/unsubscribe", **params))["resultType"] == "complete"
            assert (
                await db.fetchval(
                    "SELECT count(*) FROM event_subscriptions WHERE tenant_id = $1", flow.link["tenant_id"]
                )
                == 0
            )
            fallback = await assign(live_api, agent.id)
            # A concurrent dispatch can claim the row just before the inbox query.
            async with asyncio.timeout(5):
                while not (inbox := await call(refreshed, "handoff_inbox", agent=agent.public_id))["items"]:
                    await asyncio.sleep(0.05)
            assert [item["id"] for item in inbox["items"]] == [fallback["public_id"]]
            assert events.empty()


async def test_dot_event_rejects_foreign_agent_unsafe_url_and_bad_challenge(live_api, dot, receiver, other_tenant, db):
    flow, agent = dot
    foreign_link = await create_link(other_tenant, kind="chatgpt", label="Other workspace", scopes=["handoffs:work"])
    foreign_id = await db.fetchval(
        """
        INSERT INTO agents (tenant_id, link_id, name, public_id)
        VALUES ($1, $2, 'Other Dot', 'agt_other_dot') RETURNING public_id
        """,
        other_tenant,
        foreign_link["id"],
    )
    headers = {
        "Authorization": f"Bearer {flow.tokens['access_token']}",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2025-11-25",
    }
    legacy = await live_api.post(
        flow.resource,
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "clientInfo": {"name": "Legacy Dot", "version": "1"},
                "capabilities": {},
            },
        },
    )
    assert legacy.json()["result"]["capabilities"]["events"] == {}
    legacy = await live_api.post(
        flow.resource, headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "events/list"}
    )
    assert legacy.json()["result"]["events"][0]["name"] == EVENT
    async with mcp_client(str(live_api.base_url), flow.link, flow.tokens["access_token"]) as client:
        for args, code in (
            (subscription(foreign_id), -32602),
            (subscription(agent.public_id, "https://127.0.0.1/callback"), -32602),
            (subscription(agent.public_id, CALLBACK + "/bad-challenge"), -32015),
        ):
            with pytest.raises(MCPError) as failure:
                await rpc(client, "events/subscribe", **args)
            assert failure.value.error.code == code
        assert len(receiver[1]) == 1
        assert (
            await db.fetchval("SELECT count(*) FROM event_subscriptions WHERE tenant_id = $1", flow.link["tenant_id"])
            == 0
        )


@pytest.mark.parametrize("expired", ["subscription", "grant", "revoked"])
async def test_dot_attempt_requires_its_signed_event_and_agent_completion(
    live_api,
    tenant,
    receiver,
    db,
    monkeypatch,
    expired,
):
    monkeypatch.setattr("tests.oauth.conftest.WEB", WEB_ORIGIN)
    attempt = await request(live_api, "POST", "/api/connect-attempts", json={"product": "openai_dot"})
    path = f"/api/connect-attempts/{attempt['id']}"
    link_id = UUID(attempt["link_id"])
    link = await get_link(tenant, link_id)
    flow = await oauth_on(live_api, link)
    other = await oauth_on(live_api, link)
    events, challenges = receiver
    base = str(live_api.base_url)
    async with (
        mcp_client(base, link, flow.tokens["access_token"]) as dot_client,
        mcp_client(base, link, other.tokens["access_token"]) as wrong,
    ):
        identity = await call(dot_client, "demarly_register")
        agent = identity["agent_public_id"]
        assert (await live_api.get(path)).json()["delivery_mode"] == "checks_when_asked"
        with pytest.raises(MCPError):
            await rpc(wrong, "events/subscribe", **subscription(agent))
        assert not challenges
        subscribed = await rpc(dot_client, "events/subscribe", **subscription(agent), ttlMs=60_000)
        testing = (await live_api.get(path)).json()
        assert testing["phase"] == "testing_wake"
        assert datetime.fromisoformat(testing["subscription_expires_at"]) == datetime.fromisoformat(
            subscribed["refreshBefore"]
        )
        event, key = await asyncio.wait_for(events.get(), 10)
        assert challenges == [key] == [subscribed["id"]]
        assert event["data"]["agent"] == agent
        handoff = event["data"]["handoff"]
        assert (await call(dot_client, "handoff_inbox", agent=agent))["items"] == []
        assert (await wrong.call_tool("handoff_read", {"id": handoff})).is_error
        assert (
            await dot_client.call_tool(
                "handoff_finish", {"id": handoff, "result": {"summary": testing["delivery_check_id"]}}
            )
        ).is_error
        assert (await live_api.get(path)).json()["phase"] == "testing_wake"
        await call(dot_client, "handoff_read", id=handoff)
        await call(dot_client, "handoff_accept", id=handoff)
        assert (await live_api.get(path)).json()["phase"] == "testing_wake"
        await call(dot_client, "handoff_finish", id=handoff, result={"summary": testing["delivery_check_id"]})
        async with asyncio.timeout(10):
            while (connected := (await live_api.get(path)).json())["phase"] != "connected":
                await asyncio.sleep(0.05)
        assert connected["delivery_mode"] == "wakes_on_handoff"
        if expired == "subscription":
            await db.execute(
                "UPDATE event_subscriptions SET expires_at = now() WHERE tenant_id = $1 AND id = $2",
                tenant,
                UUID(key),
            )
        elif expired == "grant":
            await db.execute(
                """
                UPDATE oauth_grants SET access_expires_at = now(), refresh_expires_at = now()
                WHERE tenant_id = $1 AND id = (SELECT registration_grant_id FROM connect_attempts
                    WHERE tenant_id = $1 AND id = $2)
                """,
                tenant,
                UUID(attempt["id"]),
            )
        else:
            await db.execute(
                """
                UPDATE oauth_grants SET status = 'revoked' WHERE tenant_id = $1
                  AND id = (SELECT registration_grant_id FROM connect_attempts WHERE tenant_id = $1 AND id = $2)
                """,
                tenant,
                UUID(attempt["id"]),
            )
        fallback = (await live_api.get(path)).json()
        assert fallback["delivery_mode"] == "checks_when_asked"
        assert fallback["error_code"] == "dot_subscription_inactive"
        assigned = await assign(live_api, connected["agent_id"])
        async with asyncio.timeout(10):
            while (await live_api.get(f"/api/handoffs/{assigned['id']}")).json()["state"] == "queued":
                await asyncio.sleep(0.05)
        assert events.empty()
