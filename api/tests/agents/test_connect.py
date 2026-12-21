import asyncio
import json
import re
from contextlib import aclosing
from typing import get_args
from uuid import UUID, uuid4

import pytest

from demarly import events
from demarly.auth import Principal
from demarly.features.agents import connect_service, setup
from demarly.features.agents.connect_schemas import ConnectCreate
from demarly.features.agents.jobs import reconcile_connect_attempts
from demarly.features.agents.schemas import Product
from demarly.features.connectors import service as connectors
from demarly.features.knowledge import service as knowledge
from demarly.features.knowledge.schemas import PageCreate
from tests.oauth.conftest import REDIRECT, pkce_pair, query_of

BASE = "/api/connect-attempts"
MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "MCP-Protocol-Version": "2025-06-18",
}
DEFAULT_SCOPES = ["connectors:read", "handoffs:work", "kb:read"]
READ_TOOLS = {"kb_list", "kb_read", "kb_search", "kb_grep", "connectors_search", "connectors_execute"}


async def create(client, product="openai_dot", **fields):
    response = await client.post(BASE, json={"product": product, **fields})
    assert response.status_code == 201, response.text
    return response.json()


async def mint(client, attempt):
    result = await client.post(f"/api/links/{attempt['link_id']}/tokens", json={"name": "MCP test"})
    assert result.status_code == 201, result.text
    return result.json()["secret"]


async def mcp(client, attempt, token, method, params=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        body["params"] = params
    return await client.post(
        f"/mcp/l/{attempt['link_public_id']}", json=body, headers={**MCP_HEADERS, "Authorization": f"Bearer {token}"}
    )


async def tool(client, attempt, token, name, **arguments):
    response = await mcp(client, attempt, token, "tools/call", {"name": name, "arguments": arguments})
    assert response.status_code == 200, response.text
    return response.json()["result"]["structuredContent"]


async def test_concurrent_registration_and_name_collision(client, tenant, db):
    attempt = await create(client)
    assert attempt["phase"] == "waiting"
    assert attempt["mcp_url"] in attempt["setup_message"]
    assert "demarly.dot.mailbox_updated" in attempt["setup_message"]
    assert (await client.get(BASE)).json() == [attempt]
    link = (await client.get(f"/api/links/{attempt['link_id']}")).json()
    assert link["scopes"] == DEFAULT_SCOPES
    assert link["auth_mode"] == "oauth"
    token = await mint(client, attempt)

    calls = [tool(client, attempt, token, "demarly_register", display_name="  Reporter  ") for _ in range(8)]
    results = await asyncio.gather(*calls)
    assert results == [results[0]] * 8
    assert results[0]["product"] == "openai_dot"
    status = (await client.get(f"{BASE}/{attempt['id']}")).json()
    assert status["phase"] == "connected"
    assert status["delivery_mode"] == "checks_when_asked"
    assert status["registered_at"] is not None
    assert sorted(status["phase_timestamps"]) == ["authorized", "checking_tools", "connected", "waiting"]
    assert status["agent_public_id"] == results[0]["agent_public_id"]
    assert status["agent_public_id"] in status["setup_message"]
    assert "demarly_register" not in status["setup_message"]
    assert (await client.get(BASE)).json() == []
    first = (await client.get(f"/api/agents/{status['agent_id']}")).json()
    assert first["name"] == "Reporter" and first["product"] == "openai_dot"
    assert first["delivery_mode"] == "checks_when_asked"
    assert (
        await db.fetchval(
            "SELECT count(*) FROM agents WHERE tenant_id = $1 AND link_id = $2", tenant, UUID(attempt["link_id"])
        )
        == 1
    )

    second = await create(client, "grok_bot")
    response = await tool(client, second, await mint(client, second), "demarly_register", display_name="reporter")
    roster = (await client.get("/api/agents")).json()
    card = next(agent for agent in roster if agent["public_id"] == response["agent_public_id"])
    assert card["name"] == "reporter (2)" and card["product"] == "grok_bot"
    assert card["delivery_mode"] == "checks_when_asked"
    assert card["can_set_up_automatic_checking"] and not first["can_set_up_automatic_checking"]
    check = f"/api/agents/{card['id']}/automatic-checking"
    assert (await client.get(check)).status_code == 200
    # A mailbox can still check on request without a connection that supports an upgrade.
    await db.execute("DELETE FROM connect_attempts WHERE tenant_id = $1 AND id = $2", tenant, UUID(second["id"]))
    legacy = (await client.get(f"/api/agents/{card['id']}")).json()
    assert legacy["delivery_mode"] == "checks_when_asked" and not legacy["can_set_up_automatic_checking"]
    assert (await client.get(check)).status_code == 404


@pytest.mark.parametrize("product", [*get_args(Product.__value__), "grok", "bridge"])
async def test_all_products_start_with_read_scopes(client, product):
    attempt = await create(client, product)
    link = (await client.get(f"/api/links/{attempt['link_id']}")).json()
    assert link["scopes"] == DEFAULT_SCOPES
    assert link["write_policy"] == "require_approval"


@pytest.mark.parametrize(
    ("product", "command", "instruction"),
    [
        ("claude_code", "claude mcp add --transport http {name} {url}", "/mcp"),
        ("codex", "codex mcp add {name} --url {url}", "codex mcp login"),
        ("hermes_cli", "hermes mcp add {name} --url {url} --auth oauth", "sign-in"),
    ],
)
async def test_terminal_setup(client, other_tenant, product, command, instruction):
    a = await create(client, product)
    assert a["auth_mode"] == "oauth" and a["pairing_expires_at"] is None
    name = "demarly-" + a["link_public_id"][-8:]
    cli = command.split()[0]
    assert a["terminal_commands"] == {
        "add": command.format(name=name, url=a["mcp_url"]),
        "login": f"{cli} mcp login {name}" + ("" if cli == "hermes" else " --no-browser"),
        "remove": f"{cli} mcp remove {name}",
    }
    assert instruction in a["setup_steps"] and "demarly_register" in a["setup_message"]
    assert "bearer" not in a["setup_message"].lower()
    details = await client.get(f"/api/links/{a['link_id']}/setup")
    assert details.status_code == 200 and "bearer" not in details.text.lower()
    assert a["terminal_commands"]["add"] in [item["code"] for item in details.json()["snippets"]]
    assert (await client.get(f"/api/links/{a['link_id']}")).json()["token_count"] == 0
    other = await connect_service.list_active(other_tenant)
    assert not any(row.id == UUID(a["id"]) for row in other)
    assert (await client.post(f"{BASE}/{a['id']}/cancel")).json()["phase"] == "failed"
    b = await create(client, product)
    assert a["terminal_commands"]["remove"] != b["terminal_commands"]["remove"]


def test_ipv6_terminal_url_is_a_single_shell_argument():
    url = "http://[::1]:8000/mcp/l/lnk_test"
    command, _ = setup.terminal_setup("codex", url, "lnk_test")
    assert command.add == f'codex mcp add demarly-lnk_test --url "{url}"'


@pytest.mark.parametrize("fragment", ["odd path", "x&y", "x;echo", "x$var", "x'quote", "x`quote", 'x"quote'])
def test_terminal_command_omitted_for_shell_metacharacters(fragment):
    url = f"https://demarly.test/{fragment}/mcp/l/lnk_test"
    command, steps = setup.terminal_setup("codex", url, "lnk_test")
    assert command is None
    assert "OAuth" in steps


async def test_read_grants_apply_to_current_and_future_workspace_data(client, principal, other_tenant, db):
    tenant = principal.tenant_id
    return_url = "http://127.0.0.1:3100/connectors"
    await connectors.start_connection(tenant, "mail", return_url)
    await connectors.start_connection(other_tenant, "crm", return_url)
    foreign_owner = await db.fetchval("SELECT owner_user_id FROM tenants WHERE id = $1", other_tenant)
    own_page = await knowledge.create_page(tenant, principal.user_id, PageCreate(title="Owner notes", body_md="Hello"))
    foreign_page = await knowledge.create_page(
        other_tenant, foreign_owner, PageCreate(title="Foreign notes", body_md="Private")
    )
    attempt = await create(client)
    token = await mint(client, attempt)
    await connectors.start_connection(tenant, "tasks", return_url)

    grants = (await client.get("/api/connectors/grants")).json()
    assert {(g["resource_type"], g["resource_key"], g["mode"], g["explicit"]) for g in grants} == {
        ("knowledge", "all", "read", False),
        ("connector", "mail", "read", False),
        ("connector", "tasks", "read", False),
    }
    scan = await mcp(client, attempt, token, "tools/list")
    listed = {entry["name"] for entry in scan.json()["result"]["tools"]}
    assert READ_TOOLS | {"handoff_inbox"} <= listed
    assert {"kb_propose_edit", "kb_append_log"}.isdisjoint(listed)
    assert (await tool(client, attempt, token, "kb_read", page=str(own_page["id"])))["page"]["body_md"] == "Hello"
    assert (await tool(client, attempt, token, "kb_read", page=str(foreign_page["id"])))["error"]["code"] == "not_found"
    found = await tool(client, attempt, token, "connectors_search")
    assert found["connected"] == ["mail", "tasks"]
    assert {entry["toolkit"] for entry in found["tools"]} == {"mail", "tasks"}
    assert all(entry["risk"] == "read" for entry in found["tools"])
    read = await tool(client, attempt, token, "connectors_execute", tool="TASKS_LIST_TASKS")
    assert read["status"] == "executed" and read["data"]["tasks"]
    foreign = await tool(client, attempt, token, "connectors_execute", tool="CRM_LIST_DEALS")
    assert foreign["error"]["code"] == "not_connected"
    write = await tool(client, attempt, token, "connectors_execute", tool="MAIL_SEND_EMAIL")
    assert write["error"]["code"] == "forbidden"
    path = f"/api/links/{attempt['link_id']}"
    assert (await client.patch(path, json={"write_policy": "allow"})).status_code == 400
    assert (await client.patch(path, json={"scopes": [*DEFAULT_SCOPES, "connectors:write"]})).status_code == 200
    grant = await client.put(
        "/api/connectors/grants",
        json={
            "link_id": attempt["link_id"],
            "resource_type": "connector",
            "resource_key": "mail",
            "mode": "read_write",
        },
    )
    assert grant.status_code == 200, grant.text
    pending = await tool(
        client,
        attempt,
        await mint(client, attempt),
        "connectors_execute",
        tool="MAIL_SEND_EMAIL",
        arguments={"to": "owner@example.test", "subject": "Hello", "body": "Please review."},
    )
    assert pending["status"] == "pending_approval"


@pytest.mark.parametrize(("product", "harness"), [("hermes", "hermes"), ("openclaw", "mailbox"), ("custom", "mailbox")])
async def test_vps_paired_credentials_discover_read_tools(client, product, harness):
    attempt = await create(client, product)
    code = re.search(r"dvp_[A-Za-z0-9_-]+", attempt["setup_message"])[0]
    redeemed = await client.post("/api/vps/redeem", json={"code": code, "harness": harness})
    assert redeemed.status_code == 200, redeemed.text
    scan = await mcp(client, attempt, redeemed.json()["mcp_token"], "tools/list")
    listed = {entry["name"] for entry in scan.json()["result"]["tools"]}
    assert listed >= READ_TOOLS
    assert ("handoff_inbox" in listed) == (harness == "mailbox")


@pytest.mark.parametrize(
    ("product", "scope", "approved_scopes", "deny_first"),
    [
        ("openai_dot", "handoffs:work", DEFAULT_SCOPES, True),
        ("grok_bot", None, DEFAULT_SCOPES, False),
        ("openai_dot", "handoffs:work", ["handoffs:work"], False),
        ("claude_code", None, DEFAULT_SCOPES, True),
        ("codex", None, DEFAULT_SCOPES, False),
        ("hermes_cli", "handoffs:work", ["handoffs:work"], False),
    ],
)
async def test_oauth_exchange_scans_and_whoami_do_not_register(
    client, tenant, other_tenant, product, scope, approved_scopes, deny_first
):
    attempt = await create(client, product)
    registration = await client.post("/oauth/register", json={"redirect_uris": [REDIRECT]})
    assert registration.status_code == 201, registration.text
    client_id = registration.json()["client_id"]
    verifier, challenge = pkce_pair()
    async def authorize():
        params = {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": REDIRECT,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": attempt["mcp_url"],
            **({"scope": scope} if scope else {}),
        }
        start = await client.get("/oauth/authorize", params=params)
        return query_of(start.headers["location"])["request"]

    request_id = await authorize()
    request = await client.get(f"/api/oauth/requests/{request_id}")
    assert request.json()["scopes"] == DEFAULT_SCOPES
    if deny_first:
        await connect_service.record_consent_rejection(other_tenant, UUID(attempt["link_id"]))
        attempt_path = f"{BASE}/{attempt['id']}"
        assert (await client.get(attempt_path)).json()["error_code"] is None

        async with events.subscription(tenant, [events.TOPIC_TENANT]) as stream:
            denied = await client.post(f"/api/oauth/requests/{request_id}/decision", json={"approve": False})
            assert denied.status_code == 200, denied.text
            assert query_of(denied.json()["redirect_url"])["error"] == "access_denied"
            async with asyncio.timeout(3):
                while True:
                    event = await stream.get()
                    changed = event.event == "connect_attempt" and event.payload["attempt"] != attempt
                    if changed:
                        break
            assert event.payload["attempt"]["error_code"] == "consent_rejected"

        status = (await client.get(attempt_path)).json()
        assert status["phase"] == "waiting" and status["error_code"] == "consent_rejected"
        assert status["link_id"] == attempt["link_id"]
        assert status["expires_at"] == attempt["expires_at"]
        assert status["phase_timestamps"] == attempt["phase_timestamps"]
        assert status["updated_at"] != attempt["updated_at"]
        retry_request_id = await authorize()
        assert retry_request_id != request_id
        request_id = retry_request_id

    approved = await client.post(
        f"/api/oauth/requests/{request_id}/decision", json={"approve": True, "scopes": approved_scopes}
    )
    code = query_of(approved.json()["redirect_url"])["code"]
    exchanged = await client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "redirect_uri": REDIRECT,
            "code_verifier": verifier,
            "code": code,
            "resource": attempt["mcp_url"],
        },
    )
    assert exchanged.status_code == 200, exchanged.text
    assert exchanged.json()["scope"].split() == approved_scopes
    token = exchanged.json()["access_token"]
    if product == "codex":
        # A grant for one pending link must never advance a sibling in the same batch.
        sibling = await create(client, "claude_code")
        active = {str(a.id): a.phase for a in await connect_service.list_active(tenant)}
        assert active[attempt["id"]] == "authorized"
        assert active[sibling["id"]] == "waiting"
        assert await connect_service.list_active(other_tenant) == []
    state = (await client.get(f"{BASE}/{attempt['id']}")).json()
    assert state["phase"] == "authorized" and state["agent_id"] is None
    assert state["error_code"] is None

    link_path = f"/api/links/{attempt['link_id']}"
    verify = (await client.post(f"{link_path}/verify")).json()
    scan = await mcp(client, attempt, token, "tools/list")
    listed = {entry["name"] for entry in scan.json()["result"]["tools"]}
    assert listed >= {"demarly_register", "handoff_inbox"}
    assert listed & READ_TOOLS == (READ_TOOLS if approved_scopes == DEFAULT_SCOPES else set())
    metadata = (await client.get(link_path)).json()
    assert metadata["last_seen_at"] is not None and metadata["last_check_in_at"] is None
    assert (await tool(client, attempt, token, "demarly_whoami"))["agents"] == []
    metadata = (await client.get(link_path)).json()
    assert metadata["last_check_in_at"] >= verify["started_at"]
    state = (await client.get(f"{BASE}/{attempt['id']}")).json()
    assert state["phase"] == "authorized" and state["agent_id"] is None
    assert (await tool(client, attempt, token, "demarly_register"))["agent_public_id"].startswith("agt_")
    if product in {"claude_code", "codex", "hermes_cli"}:
        state = (await client.get(f"{BASE}/{attempt['id']}")).json()
        assert (state["phase"], state["delivery_mode"]) == ("connected", "checks_when_asked")
        card = (await client.get(f"/api/agents/{state['agent_id']}")).json()
        assert (card["product"], card["where"], card["adapter_type"]) == (product, "terminal", "mailbox")
        assert (await client.delete(link_path)).status_code == 204
        assert (await mcp(client, attempt, token, "tools/list")).status_code == 401


async def test_wrong_link_other_tenant_cancel_and_expiry(client, tenant, other_tenant, db):
    owner = await create(client, "hermes")
    token = await mint(client, owner)
    foreign_user = await db.fetchval("SELECT owner_user_id FROM tenants WHERE id = $1", other_tenant)
    foreign = await connect_service.create_attempt(
        Principal(user_id=foreign_user, tenant_id=other_tenant, email="other@example.test"),
        ConnectCreate(product="custom"),
    )
    assert (await client.get(f"{BASE}/{foreign.id}")).status_code == 404
    assert (await client.post(f"{BASE}/{foreign.id}/cancel")).status_code == 404
    assert (await client.post(f"/api/links/{foreign.link_id}/tokens", json={"name": "test"})).status_code == 404
    assert (
        await mcp(client, {"link_public_id": foreign.link_public_id}, token, "tools/call", {"name": "demarly_register"})
    ).status_code == 401
    assert (await connect_service.get_attempt(other_tenant, foreign.id)).phase == "waiting"

    await db.execute(
        "UPDATE connect_attempts SET expires_at = now() - interval '1 second' WHERE tenant_id = $1 AND id = $2",
        tenant,
        UUID(owner["id"]),
    )
    error = await tool(client, owner, token, "demarly_register")
    assert error["error"]["code"] == "registration_closed"
    expired = (await client.get(f"{BASE}/{owner['id']}")).json()
    assert expired["phase"] == "expired" and expired["error_code"] == "attempt_expired"
    assert expired["agent_id"] is None
    assert (await mcp(client, owner, token, "tools/list")).status_code == 401

    cancelled = await create(client, "muse")
    cancelled_token = await mint(client, cancelled)
    cancelled_path = f"{BASE}/{cancelled['id']}/cancel"
    result = (await client.post(cancelled_path)).json()
    assert (result["phase"], result["error_code"]) == ("failed", "cancelled")
    assert result == (await client.post(cancelled_path)).json()
    assert (await mcp(client, cancelled, cancelled_token, "tools/list")).status_code == 401
    assert (await client.get(BASE)).json() == []


async def test_reconnect_uses_existing_card_and_fences_old_slot(client):
    old = await create(client, "claude_duet")
    old_token = await mint(client, old)
    identity = await tool(client, old, old_token, "demarly_register")
    registered = (await client.get(f"{BASE}/{old['id']}")).json()
    agent_id = registered["agent_id"]
    path = f"/api/agents/{agent_id}"
    assert (await client.patch(path, json={"name": "Owner-chosen name"})).status_code == 200

    with_reconnect = await create(client, "claude_duet", reconnect_agent_id=agent_id)
    duplicate = await client.post(BASE, json={"product": "claude_duet", "reconnect_agent_id": agent_id})
    assert duplicate.status_code == 409
    assert (await client.get(path)).json()["link_id"] == old["link_id"]

    result = await tool(
        client, with_reconnect, await mint(client, with_reconnect), "demarly_register", display_name="Overwrite"
    )
    assert result == identity
    same_card = (await client.get(path)).json()
    assert same_card["link_id"] == with_reconnect["link_id"]
    assert same_card["name"] == "Owner-chosen name"
    assert (await tool(client, old, old_token, "demarly_register"))["error"]["code"] == "registration_closed"


async def test_sse_and_fenced_delivery_proof(client, tenant, other_tenant, event_hub, db):
    async with (
        aclosing(events.sse_events(tenant, [events.TOPIC_TENANT])) as owner_stream,
        events.subscription(other_tenant, [events.TOPIC_TENANT]) as foreign_stream,
    ):
        assert (await anext(owner_stream)).event == "ready"
        attempt = await create(client, "grok_bot")
        token = await mint(client, attempt)
        await tool(client, attempt, token, "demarly_register")
        status = (await client.get(f"{BASE}/{attempt['id']}")).json()
        attempt_id = UUID(attempt["id"])
        binding = {"link_id": UUID(attempt["link_id"]), "agent_id": UUID(status["agent_id"])}
        check = await connect_service.begin_delivery_check(tenant, attempt_id, **binding)
        proof = {"check_id": check.delivery_check_id, "mode": "wakes_on_handoff"}
        assert not await connect_service.finish_delivery_check(other_tenant, attempt_id, **binding, **proof)
        assert not await connect_service.finish_delivery_check(
            tenant, attempt_id, **binding, **{**proof, "check_id": uuid4()}
        )
        assert await connect_service.finish_delivery_check(tenant, attempt_id, **binding, **proof)
        assert not await connect_service.finish_delivery_check(tenant, attempt_id, **binding, **proof)

        frames, agent_events = [], []
        async with asyncio.timeout(3):
            while len(frames) < 6:
                frame = await anext(owner_stream)
                if frame.event == "connect_attempt":
                    frames.append(json.loads(frame.data)["attempt"])
                elif frame.event == "agent":
                    agent_events.append(json.loads(frame.data)["agent"])
        assert [frame["phase"] for frame in frames] == [
            "waiting",
            "authorized",
            "checking_tools",
            "connected",
            "testing_wake",
            "connected",
        ]
        assert frames[-1]["delivery_mode"] == "wakes_on_handoff"
        assert frames[-1]["delivery_verified_at"] and frames[-1]["delivery_check_id"] is None
        assert [agent["id"] for agent in agent_events] == [status["agent_id"]]
        assert foreign_stream._queue.empty()

        await connect_service.begin_delivery_check(tenant, attempt_id, **binding)
        await db.execute(
            "UPDATE connect_attempts SET delivery_check_expires_at = now() WHERE tenant_id = $1 AND id = $2",
            tenant,
            attempt_id,
        )
        await reconcile_connect_attempts()
        failed = (await client.get(f"{BASE}/{attempt['id']}")).json()
        assert failed["phase"] == "failed" and failed["error_code"] == "delivery_check_expired"
        assert failed["agent_id"] == status["agent_id"] and failed["delivery_mode"] == "unverified"
