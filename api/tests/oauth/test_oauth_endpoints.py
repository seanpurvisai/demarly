"""Discovery, registration, the authorization endpoint and CORS."""

from __future__ import annotations

import json

import pytest

from demarly.core import links
from demarly.mcp.oauth import clients as oauth_clients
from demarly.net import UnsafeUrlError
from tests.oauth.conftest import REDIRECT, WEB, mcp_call, query_of

# --------------------------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------------------------


async def test_401_challenge_points_at_resource_metadata(oauth_live, make_link):
    link = await make_link()
    response = await mcp_call(oauth_live.mcp_url(link["public_id"]), None)
    assert response.status_code == 401
    challenge = response.headers["www-authenticate"]
    expected = f"{oauth_live.base}/.well-known/oauth-protected-resource/mcp/l/{link['public_id']}"
    assert f'resource_metadata="{expected}"' in challenge
    # Same header shape for a link that does not exist: the hook never reveals existence.
    unknown = await mcp_call(oauth_live.mcp_url("lnk_doesnotexist"), None)
    assert unknown.headers["www-authenticate"] == challenge.replace(link["public_id"], "lnk_doesnotexist")


async def test_protected_resource_metadata(oauth_live, make_link):
    link = await make_link()
    async with oauth_live.http() as http:
        for path in (
            f"/.well-known/oauth-protected-resource/mcp/l/{link['public_id']}",
            f"/mcp/l/{link['public_id']}/.well-known/oauth-protected-resource",
        ):
            response = await http.get(path)
            assert response.status_code == 200, path
            body = response.json()
            assert body["resource"] == oauth_live.mcp_url(link["public_id"])
            assert body["authorization_servers"] == [oauth_live.base]
            assert "kb:read" in body["scopes_supported"]
        assert (await http.get("/.well-known/oauth-protected-resource")).status_code == 404
        assert (await http.get("/.well-known/oauth-protected-resource/mcp/l/not-a-link")).status_code == 404


async def test_authorization_server_metadata(oauth_live):
    async with oauth_live.http() as http:
        body = (await http.get("/.well-known/oauth-authorization-server")).json()
        assert (await http.get("/.well-known/oauth-authorization-server/elsewhere")).status_code == 404
    assert body["issuer"] == oauth_live.base
    assert body["authorization_endpoint"] == f"{oauth_live.base}/oauth/authorize"
    assert body["token_endpoint"] == f"{oauth_live.base}/oauth/token"
    assert body["registration_endpoint"] == f"{oauth_live.base}/oauth/register"
    assert body["revocation_endpoint"] == f"{oauth_live.base}/oauth/revoke"
    assert body["code_challenge_methods_supported"] == ["S256"]
    assert body["response_types_supported"] == ["code"]
    assert set(body["grant_types_supported"]) == {"authorization_code", "refresh_token"}
    assert "none" in body["token_endpoint_auth_methods_supported"]
    assert set(body["scopes_supported"]) == set(links.SCOPES)


async def test_cors_for_browser_clients(oauth_live):
    async with oauth_live.http() as http:
        preflight = await http.options(
            "/oauth/token",
            headers={"Origin": "https://inspector.example", "Access-Control-Request-Method": "POST"},
        )
        assert preflight.status_code == 204
        assert preflight.headers["access-control-allow-origin"] == "*"
        assert "POST" in preflight.headers["access-control-allow-methods"]
        registered = await http.post(
            "/oauth/register", json={"redirect_uris": [REDIRECT]}, headers={"Origin": "https://inspector.example"}
        )
        assert registered.headers["access-control-allow-origin"] == "*"
        assert "access-control-allow-credentials" not in registered.headers
        metadata = await http.get("/.well-known/oauth-authorization-server", headers={"Origin": "https://x.example"})
        assert metadata.headers["access-control-allow-origin"] == "*"
        # The principal-authenticated API keeps the app's own CORS policy.
        api = await http.get("/api/health", headers={"Origin": "https://inspector.example"})
        assert "access-control-allow-origin" not in api.headers


# --------------------------------------------------------------------------------------------
# Registration
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "error"),
    [
        ({"redirect_uris": ["http://evil.example/cb"]}, "invalid_redirect_uri"),
        ({"redirect_uris": ["https://app.example/cb#frag"]}, "invalid_redirect_uri"),
        ({"redirect_uris": ["javascript:alert(1)"]}, "invalid_redirect_uri"),
        ({"redirect_uris": []}, "invalid_redirect_uri"),
        ({"redirect_uris": [f"https://app.example/{i}" for i in range(11)]}, "invalid_redirect_uri"),
        ({"redirect_uris": [REDIRECT], "grant_types": ["client_credentials"]}, "invalid_client_metadata"),
        ({"redirect_uris": [REDIRECT], "response_types": ["token"]}, "invalid_client_metadata"),
        ({"redirect_uris": [REDIRECT], "token_endpoint_auth_method": "private_key_jwt"}, "invalid_client_metadata"),
        (["not", "an", "object"], "invalid_client_metadata"),
    ],
)
async def test_registration_rejects_bad_metadata(oauth_live, body, error):
    async with oauth_live.http() as http:
        response = await http.post("/oauth/register", json=body)
    assert response.status_code == 400
    assert response.json()["error"] == error


async def test_registration_accepts_https_loopback_and_native_schemes(oauth_live):
    uris = ["https://claude.ai/api/mcp/auth_callback", "http://localhost:6274/cb", "cursor://anysphere/cb"]
    async with oauth_live.http() as http:
        response = await http.post("/oauth/register", json={"redirect_uris": uris, "client_name": "  Many   spaces "})
    assert response.status_code == 201
    info = response.json()
    assert info["redirect_uris"] == uris and info["token_endpoint_auth_method"] == "none"
    assert "client_secret" not in info and info["client_name"] == "Many spaces"
    assert response.headers["cache-control"] == "no-store"


async def test_registration_size_cap_and_rate_limit(oauth_live, monkeypatch):
    async with oauth_live.http() as http:
        huge = {"redirect_uris": [REDIRECT], "client_name": "x" * 20_000}
        response = await http.post("/oauth/register", content=json.dumps(huge))
        assert response.status_code == 400
        from demarly.mcp.oauth import routes

        routes._limiters["register"] = routes.WindowLimiter(2)
        monkeypatch.setattr(routes, "_limiter", lambda name: routes._limiters[name])
        statuses = [
            (await http.post("/oauth/register", json={"redirect_uris": [REDIRECT]})).status_code for _ in range(3)
        ]
    assert statuses == [201, 201, 429]


async def test_confidential_client_must_authenticate(flow):
    f = await flow()
    info = await f.register(token_endpoint_auth_method="client_secret_basic")
    assert info["client_secret"].startswith("dmcs_")
    await f.authorize()
    await f.approve()
    # No secret: refused. Wrong secret: refused. Right secret (Basic): accepted.
    assert (await f.exchange()).json()["error"] == "invalid_client"
    wrong = await f.token_request(
        {
            "grant_type": "authorization_code",
            "code": f.code,
            "redirect_uri": f.redirect_uri,
            "code_verifier": f.verifier,
        },
        auth=(f.client_id, "dmcs_wrong"),
    )
    assert wrong.status_code == 401 and wrong.headers["www-authenticate"].startswith("Basic")
    ok = await f.token_request(
        {
            "grant_type": "authorization_code",
            "code": f.code,
            "redirect_uri": f.redirect_uri,
            "code_verifier": f.verifier,
        },
        auth=(f.client_id, f.client_secret),
    )
    assert ok.status_code == 200, ok.text
    # client_secret_post works too for refresh.
    refreshed = await f.token_request(
        {
            "grant_type": "refresh_token",
            "refresh_token": ok.json()["refresh_token"],
            "client_id": f.client_id,
            "client_secret": f.client_secret,
        }
    )
    assert refreshed.status_code == 200, refreshed.text


async def test_client_secret_is_stored_hashed(flow, db):
    f = await flow()
    info = await f.register(token_endpoint_auth_method="client_secret_post")
    row = await db.fetchrow("SELECT client_secret_hash FROM oauth_clients WHERE client_id = $1", info["client_id"])
    assert row["client_secret_hash"] and info["client_secret"] not in row["client_secret_hash"]


# --------------------------------------------------------------------------------------------
# Authorization endpoint
# --------------------------------------------------------------------------------------------


async def test_authorize_sends_browser_to_consent_with_server_side_request(flow, db):
    f = await flow()
    await f.register()
    response = await f.authorize()
    location = response.headers["location"]
    assert location.startswith(f"{WEB}/oauth/authorize?request=oar_")
    # Nothing but the request id travels through the browser.
    assert f.challenge not in location and f.state not in location and "redirect" not in location
    row = await db.fetchrow("SELECT * FROM oauth_requests WHERE public_id = $1", f.request_id)
    assert row["code_challenge"] == f.challenge and row["state"] == f.state and row["redirect_uri"] == REDIRECT


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({"client_id": "dmc_unknown"}, "invalid_client"),
        ({"client_id": None}, "invalid_request"),
        ({"redirect_uri": "https://attacker.example/cb"}, "invalid_redirect_uri"),
        ({"redirect_uri": None}, "invalid_redirect_uri"),
    ],
)
async def test_authorize_errors_that_never_reach_the_redirect_uri(flow, overrides, error):
    f = await flow()
    await f.register()
    response = await f.authorize(**overrides)
    location = response.headers["location"]
    assert location == f"{WEB}/oauth/authorize?error={error}"
    assert "attacker" not in location


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({"response_type": "token"}, "unsupported_response_type"),
        ({"code_challenge": None}, "invalid_request"),
        ({"code_challenge_method": "plain"}, "invalid_request"),
        ({"code_challenge": "short"}, "invalid_request"),
        ({"resource": None}, "invalid_target"),
        ({"resource": "https://other.example/mcp/l/lnk_abcdefabcdef"}, "invalid_target"),
        ({"resource": "http://127.0.0.1:1/mcp/l/lnk_abcdefabcdef"}, "invalid_target"),
        ({"scope": "handoffs:delegate"}, "invalid_scope"),
    ],
)
async def test_authorize_errors_go_back_to_the_client(flow, overrides, error):
    f = await flow()
    await f.register()
    response = await f.authorize(**overrides)
    location = response.headers["location"]
    assert location.startswith(REDIRECT + "?")
    query = query_of(location)
    assert query["error"] == error and query["state"] == f.state and query["iss"] == f.server.base


async def test_authorize_unknown_or_disabled_link(flow, oauth_live, make_link, tenant):
    f = await flow()
    await f.register()
    response = await f.authorize(resource=oauth_live.mcp_url("lnk_zzzzzzzzzzzz"))
    assert query_of(response.headers["location"])["error"] == "invalid_target"
    disabled = await make_link()
    await links.update_link(tenant, disabled["id"], status="disabled")
    response = await f.authorize(resource=oauth_live.mcp_url(disabled["public_id"]))
    assert query_of(response.headers["location"])["error"] == "invalid_target"


async def test_unknown_and_missing_scopes_default_to_the_link(flow):
    f = await flow()
    await f.register()
    await f.authorize(scope="openid offline_access")
    async with f.server.http() as http:
        view = (await http.get(f"/api/oauth/requests/{f.request_id}")).json()
    assert view["scopes"] == ["handoffs:work", "kb:read", "kb:write"]


# --------------------------------------------------------------------------------------------
# Client ID metadata documents
# --------------------------------------------------------------------------------------------


async def test_client_id_metadata_document(flow, monkeypatch, db):
    url = "https://client.example/oauth/metadata.json"
    fetched: list[str] = []

    async def fake_fetch(target: str) -> dict:
        fetched.append(target)
        return {
            "client_id": url,
            "client_name": "Hosted client",
            "redirect_uris": ["http://localhost/callback", "http://127.0.0.1/callback"],
        }

    monkeypatch.setattr(oauth_clients, "fetch_client_metadata", fake_fetch)
    f = await flow()
    f.client_id = url
    # A native client can pick a listener port when its public metadata omits the port.
    f.redirect_uri = "http://127.0.0.1:48591/callback"
    await f.authorize()
    assert f.request_id
    async with f.server.http() as http:
        view = (await http.get(f"/api/oauth/requests/{f.request_id}")).json()
    assert view["client"]["name"] == "Hosted client" and view["client"]["verified_by_url"] is True
    assert view["client"]["host"] == "client.example"
    await f.approve()
    assert (await f.exchange()).status_code == 200
    await f.authorize()  # cached: no second fetch within a day
    assert fetched == [url]


async def test_chatgpt_style_metadata_document_is_a_public_client(flow, monkeypatch):
    """ChatGPT's real document prefers private_key_jwt, also lists none, and adds the jwt-bearer
    grant. We take `none` from the plural list and ignore the grant we do not offer."""
    url = "https://chatgpt.example/oauth/client.json"

    async def fake_fetch(target: str) -> dict:
        return {
            "client_id": url,
            "client_name": "ChatGPT",
            "redirect_uris": [REDIRECT],
            "token_endpoint_auth_method": "private_key_jwt",
            "token_endpoint_auth_methods_supported": ["none", "private_key_jwt"],
            "grant_types": ["authorization_code", "refresh_token", "urn:ietf:params:oauth:grant-type:jwt-bearer"],
            "response_types": ["code"],
            "token_endpoint_auth_signing_alg": "RS256",
            "jwks_uri": "https://chatgpt.example/oauth/jwks.json",
        }

    monkeypatch.setattr(oauth_clients, "fetch_client_metadata", fake_fetch)
    f = await flow()
    f.client_id = url
    await f.authorize()
    assert f.request_id
    await f.approve()
    assert (await f.exchange()).status_code == 200


@pytest.mark.parametrize(
    "extra",
    [
        {"token_endpoint_auth_method": "private_key_jwt", "token_endpoint_auth_methods_supported": ["private_key_jwt"]},
        {"token_endpoint_auth_methods_supported": ["private_key_jwt"]},  # no singular: must not default to none
        {"token_endpoint_auth_methods_supported": "none"},
        {"grant_types": ["urn:ietf:params:oauth:grant-type:jwt-bearer"]},  # must not widen to code + refresh
    ],
)
async def test_metadata_document_needing_a_signed_assertion_is_refused(flow, monkeypatch, extra):
    async def fake_fetch(target: str) -> dict:
        return {"client_id": target, "redirect_uris": [REDIRECT], **extra}

    monkeypatch.setattr(oauth_clients, "fetch_client_metadata", fake_fetch)
    f = await flow()
    f.client_id = "https://client.example/oauth/jwt-only.json"
    response = await f.authorize()
    assert response.headers["location"] == f"{WEB}/oauth/authorize?error=invalid_client"


async def test_client_id_metadata_document_must_name_itself(flow, monkeypatch):
    async def fake_fetch(target: str) -> dict:
        return {"client_id": "https://someone-else.example/doc", "redirect_uris": [REDIRECT]}

    monkeypatch.setattr(oauth_clients, "fetch_client_metadata", fake_fetch)
    f = await flow()
    f.client_id = "https://client.example/oauth/metadata.json"
    response = await f.authorize()
    assert response.headers["location"] == f"{WEB}/oauth/authorize?error=invalid_client"


async def test_metadata_document_fetch_refuses_private_addresses():
    with pytest.raises(UnsafeUrlError):
        await oauth_clients.fetch_client_metadata("https://127.0.0.1/doc.json")
