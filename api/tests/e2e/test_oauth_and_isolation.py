"""OAuth and tenant isolation across the complete MCP tool set on the live API."""

from urllib.parse import urlsplit

from demarly.auth import Principal
from demarly.core.links import SCOPES, create_link
from demarly.features.agents.schemas import AgentCreate
from demarly.features.agents.service import create_agent
from demarly.features.handoffs.service import create_handoff
from demarly.features.knowledge.schemas import PageCreate
from demarly.features.knowledge.service import create_page
from demarly.scripts.smoke import call, mcp_client, request
from tests.e2e.conftest import MCP_ORIGIN, WEB_ORIGIN
from tests.oauth.conftest import REDIRECT, pkce_pair, query_of


async def test_browser_origin_can_obtain_oauth_token_and_call_knowledge_tool(live_api):
    http = live_api
    link = await request(
        http,
        "POST",
        "/api/links",
        json={
            "kind": "claude",
            "label": "Browser client",
            "auth_mode": "oauth",
            "scopes": ["kb:read"],
        },
    )
    await request(
        http,
        "POST",
        "/api/knowledge/pages",
        json={
            "title": "Borogrove",
            "body_md": "Borogrove is an OAuth integration fixture.",
        },
    )
    resource = link["mcp_url"]
    path = urlsplit(resource).path
    browser = {"Origin": MCP_ORIGIN}
    preflight = {
        **browser,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "Authorization, Content-Type, MCP-Protocol-Version, Mcp-Session-Id",
    }
    allowed = await http.options(path, headers=preflight)
    assert allowed.status_code == 200 and allowed.headers["access-control-allow-origin"] == MCP_ORIGIN
    assert "access-control-allow-credentials" not in allowed.headers
    refused = await http.options(path, headers={**preflight, "Origin": "https://unlisted.e2e.example"})
    assert refused.status_code == 400 and "access-control-allow-origin" not in refused.headers
    assert "access-control-allow-origin" not in (await http.get("/api/me", headers=browser)).headers

    challenge = await http.post(path, headers=browser)
    assert challenge.status_code == 401 and challenge.headers["access-control-allow-origin"] == MCP_ORIGIN
    assert "www-authenticate" in challenge.headers["access-control-expose-headers"].lower()
    metadata = await http.get(f"/.well-known/oauth-protected-resource{path}", headers=browser)
    assert metadata.headers["access-control-allow-origin"] == "*"
    assert metadata.json()["resource"] == resource

    registered = await http.post("/oauth/register", headers=browser, json={"redirect_uris": [REDIRECT]})
    assert registered.status_code == 201 and registered.headers["access-control-allow-origin"] == "*"
    client_id = registered.json()["client_id"]
    verifier, code_challenge = pkce_pair()
    authorized = await http.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": REDIRECT,
            "resource": resource,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "scope": "kb:read",
            "state": "e2e",
        },
    )
    assert authorized.status_code == 302 and authorized.headers["location"].startswith(WEB_ORIGIN)
    consent_id = query_of(authorized.headers["location"])["request"]
    decision = await request(http, "POST", f"/api/oauth/requests/{consent_id}/decision", json={"approve": True})
    code = query_of(decision["redirect_url"])
    assert code["state"] == "e2e"

    exchanged = await http.post(
        "/oauth/token",
        headers=browser,
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "redirect_uri": REDIRECT,
            "resource": resource,
            "code_verifier": verifier,
            "code": code["code"],
        },
    )
    assert exchanged.status_code == 200 and exchanged.headers["access-control-allow-origin"] == "*"
    token = exchanged.json()["access_token"]
    assert token.startswith("dmoa_")
    async with mcp_client(str(http.base_url), link, token, origin=MCP_ORIGIN) as client:
        assert (await call(client, "demarly_whoami"))["link"]["id"] == link["public_id"]
        assert (await call(client, "kb_search", query="Borogrove"))["hits"][0]["page_title"] == "Borogrove"


async def test_mcp_isolates_agents_handoffs_knowledge_and_approvals(live_api, db, principal, other_tenant, make_token):
    other = await db.fetchrow(
        "SELECT u.id, u.email FROM users u JOIN tenants t ON t.owner_user_id = u.id WHERE t.id = $1", other_tenant
    )
    principals = [principal, Principal(other["id"], other_tenant, other["email"])]
    fixtures = []
    api = str(live_api.base_url)
    for owner, marker in zip(principals, ("Celandine", "Anemone"), strict=True):
        link = await create_link(owner.tenant_id, kind="custom", label=marker, scopes=sorted(SCOPES))
        _, token, _ = await make_token(link)
        agent = await create_agent(owner, AgentCreate(name=marker, link_id=link["id"], adapter_type="mailbox"))
        page = await create_page(owner.tenant_id, owner.user_id, PageCreate(title=marker, body_md=f"{marker} fixture."))
        handoff = await create_handoff(owner.tenant_id, agent_id=agent.id, title=marker, brief=f"Check {marker}.")
        async with mcp_client(api, link, token) as client:
            approval = await call(client, "connectors_request", description=marker, reason=f"Enable {marker}.")
            assert approval["status"] == "pending"
        fixtures.append((marker, link, token, agent, page, handoff, approval))

    for own, foreign in (fixtures, fixtures[::-1]):
        marker, link, token, agent, page, handoff, approval = own
        other_marker, other_link, _, other_agent, other_page, other_handoff, other_approval = foreign
        wrong_link = await live_api.post(
            f"/mcp/l/{other_link['public_id']}", headers={"Authorization": f"Bearer {token}"}
        )
        assert wrong_link.status_code == 401
        async with mcp_client(api, link, token) as client:
            who = await call(client, "demarly_whoami")
            assert {item["public_id"] for item in who["agents"]} == {agent.public_id}
            directory = await call(client, "agents_list")
            assert marker in directory["you"] and other_marker not in directory["you"]
            assert other_agent.public_id not in {item["id"] for item in directory["agents"]}
            await call(client, "handoff_inbox")  # advertises presence and may claim the queued row
            assert (await call(client, "handoff_read", id=handoff["public_id"]))["title"] == marker
            assert (await call(client, "kb_search", query=marker))["hits"][0]["page_id"] == str(page["id"])
            assert (await call(client, "kb_search", query=other_marker))["hits"] == []
            assert (await call(client, "connectors_result", request_id=approval["request_id"]))["status"] == "pending"
            for tool, args, code in (
                ("handoff_inbox", {"agent": other_agent.public_id}, "unknown_agent"),
                ("handoff_read", {"id": other_handoff["public_id"]}, "not_found"),
                (
                    "handoff_finish",
                    {"id": other_handoff["public_id"], "result": {"summary": "Foreign write"}},
                    "not_found",
                ),
                ("kb_read", {"page": str(other_page["id"])}, "not_found"),
                ("connectors_result", {"request_id": other_approval["request_id"]}, "not_found"),
            ):
                denied = await client.call_tool(tool, args)
                assert denied.is_error and denied.structured_content["error"]["code"] == code, tool
