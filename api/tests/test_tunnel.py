"""Owner access and link authentication at the API side of a TLS tunnel."""

import httpx
import pytest
from cryptography.fernet import Fernet

from demarly.config import reset_settings
from demarly.main import create_app
from demarly.mcp.oauth.settings import reset_oauth_settings
from demarly.password_hash import hash_password
from demarly.scripts import dev
from tests.oauth.conftest import pkce_pair, query_of

PUBLIC_URL = "https://demarly.example.test"
PUBLIC_HOST = "demarly.example.test"
WEB_URL = "http://localhost:3100"
CLAUDE_ORIGIN = "https://claude.ai"
CHATGPT_ORIGIN = "https://chatgpt.com"
TUNNEL_HEADERS = {
    "Host": PUBLIC_HOST,
    "Cf-Connecting-Ip": "203.0.113.42",
    "Cf-Ray": "test-cloudflare-ray",
    "X-Forwarded-For": "203.0.113.42",
    "X-Forwarded-Proto": "https",
}


def test_tunnel_refuses_local_before_starting_services(monkeypatch, capsys):
    monkeypatch.setattr(dev.sys, "argv", ["dev", "--tunnel"])
    monkeypatch.setattr(dev.signal, "signal", lambda *_: None)
    monkeypatch.setattr(dev.Stack, "start", lambda *_: pytest.fail("unexpected child"))
    assert dev.main() == 1
    assert "requires AUTH_MODE=password" in capsys.readouterr().err


def test_tunnel_token_only_reaches_cloudflared_environment(monkeypatch):
    token = "test-tunnel-token"
    monkeypatch.setenv("AUTH_MODE", "password")
    monkeypatch.delenv("PUBLIC_WEB_URL", raising=False)
    monkeypatch.setenv("CLOUDFLARE_TUNNEL_TOKEN", token)
    monkeypatch.setattr(dev.sys, "argv", ["dev", "--tunnel", "--web-port", "3350"])
    monkeypatch.setattr(dev.signal, "signal", lambda *_: None)
    monkeypatch.setattr(dev.shutil, "which", lambda _: "cloudflared")
    children = []

    def service(self, name, *args, reuse=True):
        if name == "api":
            assert not reuse

    def capture(cmd, **kwargs):
        children.append((cmd, kwargs["env"]))
        raise KeyboardInterrupt

    monkeypatch.setattr(dev.Stack, "service", service)
    monkeypatch.setattr(dev.subprocess, "Popen", capture)
    monkeypatch.setattr(dev.Stack, "run", lambda *_: None)
    assert dev.main() == 0
    ((command, env),) = children
    assert command == ["cloudflared", "tunnel", "run"]
    assert env["TUNNEL_TOKEN"] == token
    assert "CLOUDFLARE_TUNNEL_TOKEN" not in env
    assert env["PUBLIC_WEB_URL"] == "http://localhost:3350"
    stack = dev.Stack({"CLOUDFLARE_TUNNEL_TOKEN": token, "TUNNEL_TOKEN": token})
    try:
        with pytest.raises(KeyboardInterrupt):
            stack.start("api", ["api"], dev.API_DIR)
        assert "TUNNEL_TOKEN" not in children[-1][1]
        assert "CLOUDFLARE_TUNNEL_TOKEN" not in children[-1][1]
    finally:
        stack.close()


@pytest.mark.parametrize(
    "headers",
    [
        {"CF-Connecting-IP": "127.0.0.1"},
        {"Cf-Ray": ""},
        {"X-Forwarded-For": "127.0.0.1"},
        {"X-Forwarded-Host": "localhost"},
        {"X-Forwarded-Proto": "https"},
        {"Forwarded": "for=127.0.0.1"},
        {"Host": PUBLIC_HOST},
        {"Host": "localhost.example.test"},
    ],
)
async def test_owner_refuses_proxy_markers_and_nonlocal_hosts(client, headers):
    response = await client.get("/api/me", headers=headers)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "local_owner_only"


async def test_owner_refuses_non_loopback_peer(app):
    transport = httpx.ASGITransport(app=app, client=("192.0.2.10", 12345))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8160") as http:
        response = await http.get("/api/me")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "local_owner_only"


async def test_owner_accepts_local_ui_and_cors_preflight(client, principal):
    headers = {"Origin": WEB_URL, "Host": "localhost:8160"}
    preflight = await client.options("/api/me", headers={**headers, "Access-Control-Request-Method": "GET"})
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == WEB_URL
    response = await client.get("/api/me", headers=headers)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == WEB_URL
    assert response.json()["tenant"]["id"] == str(principal.tenant_id)


@pytest.fixture
async def tunnel_client(db, monkeypatch):
    with monkeypatch.context() as env:
        env.setenv("AUTH_MODE", "password")
        env.setenv("OWNER_PASSWORD_HASH", hash_password("tunnel fixture password"))
        env.setenv("SECRETS_KEY", Fernet.generate_key().decode())
        env.setenv("WEB_ORIGINS", WEB_URL)
        env.setenv("PUBLIC_API_URL", PUBLIC_URL)
        env.setenv("PUBLIC_WEB_URL", WEB_URL)
        env.setenv("MCP_ORIGINS", f"{CLAUDE_ORIGIN},{CHATGPT_ORIGIN}")
        reset_settings()
        reset_oauth_settings()
        try:
            app = create_app()
            transport = httpx.ASGITransport(app=app)
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(transport=transport, base_url=PUBLIC_URL) as http,
            ):
                yield http
        finally:
            reset_settings()
            reset_oauth_settings()


async def test_tunnel_oauth_discovery_consent_and_bearer_tool_call(tunnel_client, make_link, other_tenant):
    http = tunnel_client
    link = await make_link(kind="claude", scopes=["kb:read"], auth_mode="oauth")
    mcp_path = f"/mcp/l/{link['public_id']}"
    resource = PUBLIC_URL + mcp_path
    metadata_path = "/.well-known/oauth-protected-resource" + mcp_path

    metadata = await http.get(metadata_path, headers=TUNNEL_HEADERS)
    assert metadata.status_code == 200
    assert metadata.json()["resource"] == resource
    assert metadata.json()["authorization_servers"] == [PUBLIC_URL]
    auth_server = await http.get("/.well-known/oauth-authorization-server", headers=TUNNEL_HEADERS)
    assert auth_server.status_code == 200
    assert auth_server.json()["issuer"] == PUBLIC_URL
    for key, path in {
        "authorization_endpoint": "/oauth/authorize",
        "registration_endpoint": "/oauth/register",
        "token_endpoint": "/oauth/token",
        "revocation_endpoint": "/oauth/revoke",
    }.items():
        assert auth_server.json()[key] == PUBLIC_URL + path

    for origin in (CLAUDE_ORIGIN, CHATGPT_ORIGIN, PUBLIC_URL):
        preflight = await http.options(
            mcp_path,
            headers={**TUNNEL_HEADERS, "Origin": origin, "Access-Control-Request-Method": "POST"},
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == origin
        assert "access-control-allow-credentials" not in preflight.headers

    mcp_headers = {
        **TUNNEL_HEADERS,
        "Origin": CLAUDE_ORIGIN,
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2025-06-18",
    }
    rpc = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "demarly_whoami", "arguments": {}},
    }
    unauthenticated = await http.post(mcp_path, headers=mcp_headers, json=rpc)
    assert unauthenticated.status_code == 401
    assert f'resource_metadata="{PUBLIC_URL}{metadata_path}"' in unauthenticated.headers["www-authenticate"]

    redirect_uri = f"{CLAUDE_ORIGIN}/callback"
    registration = await http.post("/oauth/register", headers=TUNNEL_HEADERS, json={"redirect_uris": [redirect_uri]})
    assert registration.status_code == 201
    client_id = registration.json()["client_id"]
    verifier, challenge = pkce_pair()
    authorize = await http.get(
        "/oauth/authorize",
        headers=TUNNEL_HEADERS,
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": resource,
            "state": "tunnel-state",
        },
    )
    assert authorize.status_code == 302
    assert authorize.headers["location"].startswith(f"{WEB_URL}/oauth/authorize?request=")
    request_id = query_of(authorize.headers["location"])["request"]
    consent = f"/api/oauth/requests/{request_id}/decision"
    assert (await http.post(consent, headers=TUNNEL_HEADERS, json={"approve": True})).status_code == 401
    login = await http.post(
        "/api/auth/login", headers={"Origin": WEB_URL}, json={"password": "tunnel fixture password"}
    )
    assert login.status_code == 204
    tunneled_consent = await http.post(consent, headers=TUNNEL_HEADERS, json={"approve": True})
    assert tunneled_consent.status_code == 403
    assert tunneled_consent.json()["error"]["code"] == "owner_origin_required"
    approved = await http.post(consent, headers={"Origin": WEB_URL}, json={"approve": True})
    assert approved.status_code == 200
    callback = approved.json()["redirect_url"]
    assert callback.split("?", 1)[0] == redirect_uri
    params = query_of(callback)
    assert params["iss"] == PUBLIC_URL
    assert params["state"] == "tunnel-state"

    exchange = await http.post(
        "/oauth/token",
        headers=TUNNEL_HEADERS,
        data={
            "grant_type": "authorization_code",
            "code": params["code"],
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
            "resource": resource,
        },
    )
    assert exchange.status_code == 200
    token = exchange.json()["access_token"]
    authenticated = {**mcp_headers, "Authorization": f"Bearer {token}"}
    called = await http.post(mcp_path, headers=authenticated, json=rpc)
    assert called.status_code == 200
    assert called.headers["access-control-allow-origin"] == CLAUDE_ORIGIN
    assert called.json()["result"]["structuredContent"]["link"]["id"] == link["public_id"]

    other_link = await make_link(tenant_id=other_tenant, scopes=["kb:read"])
    wrong_link = await http.post(f"/mcp/l/{other_link['public_id']}", headers=authenticated, json=rpc)
    assert wrong_link.status_code == 401

    wrong_host = await http.post(mcp_path, headers={**authenticated, "Host": "untrusted.example"}, json=rpc)
    assert wrong_host.status_code == 421
    wrong_origin = await http.post(mcp_path, headers={**authenticated, "Origin": "https://untrusted.example"}, json=rpc)
    assert wrong_origin.status_code == 403
