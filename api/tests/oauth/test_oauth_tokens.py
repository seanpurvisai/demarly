"""Token endpoint, refresh rotation, revocation, the MCP resolver, consent API and tenant isolation."""

from __future__ import annotations

from demarly.core import links
from tests.oauth.conftest import mcp_call, query_of


async def _rows(db, sql: str, *args):
    return await db.fetch(sql, *args)


# --------------------------------------------------------------------------------------------
# Code exchange
# --------------------------------------------------------------------------------------------


async def test_happy_path_by_hand(flow, db):
    f = await flow()
    tokens = await f.full()
    assert tokens["token_type"] == "Bearer" and tokens["expires_in"] == 3600
    assert tokens["scope"] == "kb:read kb:write"
    assert tokens["access_token"].startswith("dmoa_") and tokens["refresh_token"].startswith("dmor_")
    response = await mcp_call(f.resource, tokens["access_token"])
    assert response.status_code == 200
    names = {t["name"] for t in response.json()["result"]["tools"]}
    assert "demarly_whoami" in names
    # Only hashes are stored.
    grant = await db.fetchrow("SELECT * FROM oauth_grants")
    stored = " ".join(str(v) for v in grant.values())
    for secret in (tokens["access_token"], tokens["refresh_token"], f.code):
        assert secret not in stored


async def test_token_response_headers(flow):
    f = await flow()
    await f.register()
    await f.authorize()
    await f.approve()
    response = await f.exchange()
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"
    bad = await f.exchange()
    assert bad.headers["cache-control"] == "no-store" and bad.json()["error"] == "invalid_grant"


async def test_wrong_pkce_verifier(flow):
    f = await flow()
    await f.register()
    await f.authorize()
    await f.approve()
    response = await f.exchange(code_verifier="x" * 64)
    assert response.status_code == 400 and response.json()["error"] == "invalid_grant"
    assert (await f.exchange(code_verifier=None)).json()["error"] == "invalid_grant"
    assert (await f.exchange()).status_code == 200  # the right verifier still works within the lifetime


async def test_code_reuse_revokes_the_grant(flow, db):
    f = await flow()
    tokens = await f.full()
    assert (await mcp_call(f.resource, tokens["access_token"])).status_code == 200
    again = await f.exchange()
    assert again.status_code == 400 and again.json()["error"] == "invalid_grant"
    assert (await mcp_call(f.resource, tokens["access_token"])).status_code == 401
    assert (await f.refresh(tokens["refresh_token"])).json()["error"] == "invalid_grant"
    row = await db.fetchrow("SELECT status, revoked_reason FROM oauth_grants")
    assert (row["status"], row["revoked_reason"]) == ("revoked", "code_reuse")


async def test_redirect_uri_must_match_at_token(flow):
    f = await flow()
    await f.register(redirect_uris=["http://127.0.0.1:47011/callback", "http://127.0.0.1:47011/other"])
    await f.authorize()
    await f.approve()
    assert (await f.exchange(redirect_uri="http://127.0.0.1:47011/other")).json()["error"] == "invalid_grant"
    assert (await f.exchange(redirect_uri=None)).json()["error"] == "invalid_grant"
    assert (await f.exchange()).status_code == 200


async def test_wrong_resource_at_token(flow, make_link, oauth_live):
    f = await flow()
    other = await make_link()
    await f.register()
    await f.authorize()
    await f.approve()
    response = await f.exchange(resource=oauth_live.mcp_url(other["public_id"]))
    assert response.json()["error"] == "invalid_target"
    assert (await f.exchange(resource=None)).status_code == 200  # resource is optional at the token endpoint


async def test_code_is_bound_to_its_client(flow):
    f = await flow()
    await f.register()
    await f.authorize()
    await f.approve()
    thief = await flow(link=f.link)
    await thief.register()
    response = await f.exchange(client_id=thief.client_id)
    assert response.json()["error"] == "invalid_grant"
    assert (await f.exchange()).status_code == 200


async def test_expired_code(flow, clock):
    f = await flow()
    await f.register()
    await f.authorize()
    await f.approve()
    clock.advance(seconds=91)
    response = await f.exchange()
    assert response.json() == {"error": "invalid_grant", "error_description": "The authorization code has expired."}


async def test_unsupported_grant_and_form_rules(flow):
    f = await flow()
    await f.register()
    async with f.server.http() as http:
        r = await http.post("/oauth/token", data={"grant_type": "client_credentials", "client_id": f.client_id})
        assert r.json()["error"] == "unsupported_grant_type"
        r = await http.post("/oauth/token", json={"grant_type": "authorization_code"})
        assert r.json()["error"] == "invalid_request"
        r = await http.post(
            "/oauth/token",
            content="grant_type=authorization_code&code=a&code=b",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert r.json()["error"] == "invalid_request"
        r = await http.post("/oauth/token", data={"grant_type": "authorization_code", "client_id": "dmc_nope"})
        assert r.status_code == 401 and r.json()["error"] == "invalid_client"


# --------------------------------------------------------------------------------------------
# Access tokens at the MCP endpoint
# --------------------------------------------------------------------------------------------


async def test_access_token_only_works_on_its_link(flow, make_link, oauth_live):
    f = await flow()
    tokens = await f.full()
    other = await make_link()
    assert (await mcp_call(oauth_live.mcp_url(other["public_id"]), tokens["access_token"])).status_code == 401


async def test_expired_access_token_then_refresh(flow, clock):
    f = await flow()
    tokens = await f.full()
    clock.advance(seconds=3601)
    response = await mcp_call(f.resource, tokens["access_token"])
    assert response.status_code == 401
    assert 'error="invalid_token"' in response.headers["www-authenticate"]
    refreshed = await f.refresh()
    assert refreshed.status_code == 200
    assert (await mcp_call(f.resource, f.tokens["access_token"])).status_code == 200


async def test_expired_refresh_token(flow, clock):
    f = await flow()
    await f.full()
    clock.advance(days=31)
    assert (await f.refresh()).json()["error"] == "invalid_grant"


async def test_disabled_link_refuses_tokens_and_refresh(flow, tenant):
    f = await flow()
    tokens = await f.full()
    await links.update_link(tenant, f.link["id"], status="disabled")
    assert (await mcp_call(f.resource, tokens["access_token"])).status_code == 401
    assert (await f.refresh()).json()["error"] == "invalid_grant"
    await links.update_link(tenant, f.link["id"], status="active")
    assert (await mcp_call(f.resource, tokens["access_token"])).status_code == 200


async def test_scopes_are_grant_intersect_link(flow, tenant):
    f = await flow()
    await f.register()
    await f.authorize(scope="kb:read kb:write handoffs:work")
    await f.approve(scopes=["kb:read", "handoffs:work"])  # the user narrows on the consent page
    await f.exchange()
    assert f.tokens["scope"] == "handoffs:work kb:read"
    await links.update_link(tenant, f.link["id"], scopes=["kb:read", "kb:write"])  # the link narrows later
    result = await mcp_call(
        f.resource, f.tokens["access_token"], "tools/call", {"name": "demarly_whoami", "arguments": {}}
    )
    assert result.json()["result"]["structuredContent"]["scopes"] == ["kb:read"]


async def test_bearer_tokens_keep_working_with_oauth_loaded(oauth_live, make_token):
    _, plaintext, link = await make_token()
    assert (await mcp_call(oauth_live.mcp_url(link["public_id"]), plaintext)).status_code == 200


# --------------------------------------------------------------------------------------------
# Refresh rotation and revocation
# --------------------------------------------------------------------------------------------


async def test_refresh_rotation_and_reuse_detection(flow, db):
    f = await flow()
    first = await f.full()
    second = (await f.refresh()).json()
    assert second["refresh_token"] != first["refresh_token"]
    assert (await mcp_call(f.resource, first["access_token"])).status_code == 401
    assert (await mcp_call(f.resource, second["access_token"])).status_code == 200
    third = (await f.refresh()).json()
    # Replaying the first refresh token (rotated away twice) revokes the whole grant.
    replay = await f.refresh(first["refresh_token"])
    assert replay.json()["error"] == "invalid_grant"
    assert (await mcp_call(f.resource, third["access_token"])).status_code == 401
    assert (await f.refresh(third["refresh_token"])).json()["error"] == "invalid_grant"
    row = await db.fetchrow("SELECT status, revoked_reason FROM oauth_grants")
    assert (row["status"], row["revoked_reason"]) == ("revoked", "refresh_reuse")


async def test_refresh_cannot_widen_scopes(flow):
    f = await flow()
    await f.full()
    response = await f.token_request(
        {
            "grant_type": "refresh_token",
            "refresh_token": f.tokens["refresh_token"],
            "client_id": f.client_id,
            "scope": "kb:read handoffs:delegate",
        }
    )
    assert response.json()["error"] == "invalid_scope"


async def test_other_client_cannot_revoke_with_retired_refresh_token(flow):
    f = await flow()
    first = await f.full()
    current = (await f.refresh()).json()
    other = await flow(link=f.link)
    await other.register()
    assert (await other.refresh(first["refresh_token"])).json()["error"] == "invalid_grant"
    assert (await mcp_call(f.resource, current["access_token"])).status_code == 200


async def test_explicit_scope_cannot_be_widened_by_wizard_defaults(flow, tenant):
    f = await flow()
    await links.update_link(tenant, f.link["id"], config={"connect_default_scopes": ["kb:read", "kb:write"]})
    await f.register()
    typo = await f.authorize(scope="kb:reed")
    assert query_of(typo.headers["location"])["error"] == "invalid_scope"
    await f.authorize(scope="handoffs:work")
    async with f.server.http() as http:
        view = (await http.get(f"/api/oauth/requests/{f.request_id}")).json()
    assert view["scopes"] == ["handoffs:work", "kb:read"]
    assert view["requested_scopes"] == ["handoffs:work"]
    assert (await f.decide(scopes=["kb:write"])).status_code == 400
    await f.approve()
    assert (await f.exchange()).json()["scope"] == "handoffs:work"


async def test_revocation_endpoint(flow):
    f = await flow()
    tokens = await f.full()
    other = await flow(link=f.link)
    other_tokens = await other.full()
    async with f.server.http() as http:
        # Unknown token: 200, nothing happens. Another client's token: 200, not revoked.
        assert (
            await http.post("/oauth/revoke", data={"token": "dmoa_nope", "client_id": f.client_id})
        ).status_code == 200
        r = await http.post("/oauth/revoke", data={"token": other_tokens["access_token"], "client_id": f.client_id})
        assert r.status_code == 200
        assert (await mcp_call(other.resource, other_tokens["access_token"])).status_code == 200
        # Revoking the access token ends the grant, refresh token included.
        r = await http.post("/oauth/revoke", data={"token": tokens["access_token"], "client_id": f.client_id})
        assert r.status_code == 200
    assert (await mcp_call(f.resource, tokens["access_token"])).status_code == 401
    assert (await f.refresh()).json()["error"] == "invalid_grant"


# --------------------------------------------------------------------------------------------
# Consent API
# --------------------------------------------------------------------------------------------


async def test_consent_view_and_decision_rules(flow, db):
    f = await flow()
    await f.register()
    await f.authorize()
    async with f.server.http() as http:
        view = (await http.get(f"/api/oauth/requests/{f.request_id}")).json()
        assert view["link"]["label"] == "Claude account" and view["link"]["kind"] == "claude"
        assert view["redirect_host"] == "127.0.0.1" and view["client"]["name"] == "Test client"
        assert view["scopes"] == ["kb:read", "kb:write"]
        bad = await http.post(
            f"/api/oauth/requests/{f.request_id}/decision", json={"approve": True, "scopes": ["handoffs:work"]}
        )
        assert bad.status_code == 400
        unknown = await http.post(
            f"/api/oauth/requests/{f.request_id}/decision", json={"approve": True, "scopes": ["nope"]}
        )
        assert unknown.status_code == 400
    await f.approve()
    async with f.server.http() as http:
        again = await http.post(f"/api/oauth/requests/{f.request_id}/decision", json={"approve": True})
        assert again.status_code == 410 and again.json()["error"]["code"] == "request_expired"
        assert (await http.get(f"/api/oauth/requests/{f.request_id}")).status_code == 410
        assert (await http.get("/api/oauth/requests/oar_unknown")).status_code == 404
        assert (await http.get("/api/oauth/requests/not-an-id")).status_code == 404


async def test_denied_consent(flow, db):
    f = await flow()
    await f.register()
    await f.authorize()
    response = await f.decide(False)
    assert response.status_code == 200
    body = response.json()
    assert body["approved"] is False
    query = query_of(body["redirect_url"])
    assert query["error"] == "access_denied" and query["state"] == f.state and "code" not in query
    assert await db.fetchval("SELECT count(*) FROM oauth_grants") == 0
    assert await db.fetchval("SELECT count(*) FROM activity_log WHERE action = 'oauth.consent_denied'") == 1


async def test_expired_request(flow, clock):
    f = await flow()
    await f.register()
    await f.authorize()
    clock.advance(minutes=11)
    response = await f.decide(True)
    assert response.status_code == 410


async def test_another_tenants_request_is_not_reachable(flow, make_link, other_tenant, db):
    theirs = await make_link(tenant_id=other_tenant, kind="claude", label="Their Claude")
    f = await flow(link=theirs)
    await f.register()
    await f.authorize()
    assert f.request_id
    async with f.server.http() as http:  # the local owner, who is not in other_tenant
        assert (await http.get(f"/api/oauth/requests/{f.request_id}")).status_code == 404
        r = await http.post(f"/api/oauth/requests/{f.request_id}/decision", json={"approve": True})
        assert r.status_code == 404
    assert await db.fetchval("SELECT count(*) FROM oauth_grants") == 0


# --------------------------------------------------------------------------------------------
# Management API and hygiene
# --------------------------------------------------------------------------------------------


async def test_list_and_revoke_grants(flow, db):
    f = await flow()
    tokens = await f.full()
    async with f.server.http() as http:
        grants = (await http.get(f"/api/oauth/links/{f.link['id']}/grants")).json()
        assert len(grants) == 1
        grant = grants[0]
        assert grant["client"]["name"] == "Test client" and grant["scopes"] == ["kb:read", "kb:write"]
        assert grant["status"] == "active" and grant["created_at"]
        revoked = (await http.delete(f"/api/oauth/grants/{grant['id']}")).json()
        assert revoked["status"] == "revoked" and revoked["revoked_reason"] == "user"
        assert (await http.get(f"/api/oauth/links/{f.link['id']}/grants")).json() == []
        listed = (await http.get(f"/api/oauth/links/{f.link['id']}/grants?include_revoked=true")).json()
        assert [g["status"] for g in listed] == ["revoked"]
    assert (await mcp_call(f.resource, tokens["access_token"])).status_code == 401
    row = await db.fetchrow("SELECT actor_type, details FROM activity_log WHERE action = 'oauth.grant_revoked'")
    assert row["actor_type"] == "user" and row["details"] == {"reason": "user"}


async def test_management_is_tenant_isolated(flow, make_link, other_tenant, db, tenant):
    theirs = await make_link(tenant_id=other_tenant)
    f = await flow(link=theirs)
    await f.register()
    await f.authorize()
    # Approve as the other tenant's user would (service call with their principal).
    from demarly.auth import Principal
    from demarly.mcp.oauth import service

    owner = await db.fetchval("SELECT owner_user_id FROM tenants WHERE id = $1", other_tenant)
    decided = await service.decide(
        Principal(user_id=owner, tenant_id=other_tenant, email="x@example.test"),
        f.request_id,
        approve=True,
        scopes=None,
    )
    f.code = query_of(decided["redirect_url"])["code"]
    tokens = (await f.exchange()).json()
    grant_id = await db.fetchval("SELECT id FROM oauth_grants WHERE tenant_id = $1", other_tenant)
    async with f.server.http() as http:  # as the local owner
        assert (await http.get(f"/api/oauth/links/{theirs['id']}/grants")).status_code == 404
        assert (await http.delete(f"/api/oauth/grants/{grant_id}")).status_code == 404
    assert (await mcp_call(f.resource, tokens["access_token"])).status_code == 200
    # Their token is useless on our links.
    ours = await make_link()
    assert (await mcp_call(f.server.mcp_url(ours["public_id"]), tokens["access_token"])).status_code == 401
    assert ours["tenant_id"] == tenant


async def test_no_secrets_in_activity_rows(flow, db):
    f = await flow()
    tokens = await f.full()
    await f.refresh()
    await f.exchange()  # reuse -> revoke
    details = " ".join(str(r["details"]) for r in await db.fetch("SELECT details FROM activity_log"))
    assert "dmoa_" not in details and "dmor_" not in details and "dmoc_" not in details
    assert tokens["access_token"] not in details
    actions = {r["action"] for r in await db.fetch("SELECT action FROM activity_log")}
    assert {"oauth.grant_created", "oauth.grant_revoked"} <= actions


async def test_sweep_removes_stale_requests(flow, clock, db):
    from demarly.mcp.oauth import service

    f = await flow()
    await f.register()
    await f.authorize()
    clock.advance(days=2)
    assert await service.sweep_expired() == 1
    assert await db.fetchval("SELECT count(*) FROM oauth_requests") == 0
