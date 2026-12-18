"""Owner sessions on the real database, including the public OAuth and MCP boundaries."""

import asyncio
import hashlib

import httpx
import pytest
from cryptography.fernet import Fernet

from demarly.config import reset_settings
from demarly.main import create_app
from demarly.mcp.oauth.settings import reset_oauth_settings
from demarly.password_auth import GLOBAL_LOGIN_ATTEMPTS, LOGIN_ATTEMPTS, SESSION_COOKIE, SESSION_SECONDS
from demarly.password_hash import PasswordHash, hash_password
from demarly.scripts import hash_password as hash_cli
from tests.oauth.conftest import pkce_pair, query_of

PUBLIC = "https://demarly.example.test"
LOCAL_WEB = "http://localhost:3210"
PASSWORD = "owner test-only password ǂ"
ORIGIN = {"Origin": PUBLIC}
CLIENT_IP_HEADER = "X-Demarly-Client-IP"
LOGIN = "/api/auth/login"
LOGOUT = "/api/auth/logout"


def test_minimum_applies_only_to_new_hashes(monkeypatch, capsys):
    short = "x" * 11
    with pytest.raises(ValueError, match="12"):
        hash_password(short)
    monkeypatch.setattr(hash_cli, "getpass", lambda _: short)
    with pytest.raises(SystemExit, match="12"):
        hash_cli.main()
    assert not capsys.readouterr().out
    assert PasswordHash.parse(hash_password(short + "y")).verify(short + "y")
    salt = bytes(16)
    digest = hashlib.scrypt(short.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2, dklen=32)
    assert PasswordHash(salt, digest).verify(short)


@pytest.fixture
async def password_app(db, monkeypatch):
    with monkeypatch.context() as env:
        env.setenv("AUTH_MODE", "password")
        env.setenv("SECRETS_KEY", Fernet.generate_key().decode())
        env.setenv("OWNER_PASSWORD_HASH", hash_password(PASSWORD))
        env.setenv("PUBLIC_API_URL", PUBLIC)
        env.setenv("PUBLIC_WEB_URL", PUBLIC)
        env.setenv("WEB_ORIGINS", LOCAL_WEB)
        reset_settings()
        reset_oauth_settings()
        try:
            app = create_app()
            async with app.router.lifespan_context(app):
                yield app
        finally:
            reset_settings()
            reset_oauth_settings()


@pytest.fixture
async def password_client(password_app):
    transport = httpx.ASGITransport(app=password_app, client=("203.0.113.10", 1234))
    async with httpx.AsyncClient(transport=transport, base_url=PUBLIC) as client:
        yield client


async def _login(client, *, headers=ORIGIN, password=PASSWORD):
    return await client.post(LOGIN, json={"password": password}, headers=headers)


async def test_session_bootstrap_cookie_rotation_and_logout(password_client, db):
    client = password_client
    owner = await db.fetchrow(
        "SELECT t.id AS tenant, u.id AS owner FROM tenants t JOIN users u ON u.id = t.owner_user_id"
    )
    assert owner
    denied = await client.get("/api/me")
    assert denied.status_code == 401
    assert denied.json()["error"]["code"] == "owner_sign_in_required"
    assert (await client.get("/api/activity")).status_code == 401

    rejected = await _login(client, password="incorrect")
    assert rejected.status_code == 401
    assert "set-cookie" not in rejected.headers
    signed_in = await _login(client)
    assert signed_in.status_code == 204
    cookie = signed_in.headers["set-cookie"].lower()
    for attribute in (
        f"{SESSION_COOKIE.lower()}=",
        "httponly",
        "secure",
        "path=/",
        "samesite=lax",
        f"max-age={SESSION_SECONDS}",
    ):
        assert attribute in cookie
    assert "domain=" not in cookie
    assert signed_in.headers["cache-control"] == "no-store"
    old_token = client.cookies[SESSION_COOKIE]
    me = (await client.get("/api/me")).json()
    assert me["auth_mode"] == "password"
    assert me["tenant"]["id"] == str(owner["tenant"])
    assert me["user"]["id"] == str(owner["owner"])
    assert await db.fetchval("SELECT token_hash FROM owner_sessions") == hashlib.sha256(old_token.encode()).digest()

    assert (await _login(client)).status_code == 204
    new_token = client.cookies[SESSION_COOKIE]
    assert new_token != old_token
    assert (await client.get("/api/me", headers={"Cookie": f"{SESSION_COOKIE}={old_token}"})).status_code == 401
    assert (await client.get("/api/me")).status_code == 200
    logout = await client.post(LOGOUT, headers=ORIGIN)
    assert logout.status_code == 204
    assert "max-age=0" in logout.headers["set-cookie"].lower()
    assert SESSION_COOKIE not in client.cookies
    assert (await client.get("/api/me", headers={"Cookie": f"{SESSION_COOKIE}={new_token}"})).status_code == 401


async def test_expired_session_is_rejected(password_client, db):
    client = password_client
    assert (await _login(client)).status_code == 204
    await db.execute("UPDATE owner_sessions SET expires_at = now() - interval '1 second'")
    assert (await client.get("/api/me")).status_code == 401


async def test_login_rate_limit_is_per_ip_and_atomic(password_app, password_client, db):
    client = password_client
    results = await asyncio.gather(
        *(
            _login(
                client,
                password="incorrect",
                headers={**ORIGIN, "CF-Connecting-IP": f"203.0.113.{i}", CLIENT_IP_HEADER: f"192.0.2.{i}"},
            )
            for i in range(1, LOGIN_ATTEMPTS + 2)
        )
    )
    assert [r.status_code for r in results].count(401) == LOGIN_ATTEMPTS
    limited = next(r for r in results if r.status_code == 429)
    assert limited.headers["retry-after"] == "60"
    assert (await _login(client)).status_code == 429

    transport = httpx.ASGITransport(app=password_app, client=("203.0.113.11", 1234))
    async with httpx.AsyncClient(transport=transport, base_url=PUBLIC) as other_ip:
        assert (await _login(other_ip)).status_code == 204
    await db.execute("UPDATE owner_login_limits SET window_ends_at = now() - interval '1 second'")
    assert (await _login(client)).status_code == 204


@pytest.fixture
def trusted_client_header(monkeypatch):
    with monkeypatch.context() as env:
        env.setenv("TRUSTED_CLIENT_IP_HEADER", CLIENT_IP_HEADER)
        reset_settings()
        try:
            yield
        finally:
            reset_settings()


async def test_login_uses_valid_client_ip_from_trusted_worker(trusted_client_header, password_client, db):
    client = password_client
    worker_headers = {**ORIGIN, CLIENT_IP_HEADER: "203.0.113.41"}
    for _ in range(LOGIN_ATTEMPTS):
        assert (await _login(client, headers=worker_headers, password="incorrect")).status_code == 401
    assert (await _login(client, headers={**ORIGIN, CLIENT_IP_HEADER: "::ffff:203.0.113.41"})).status_code == 429
    assert (await _login(client, headers={**ORIGIN, CLIENT_IP_HEADER: "2001:db8::42"})).status_code == 204

    for headers in (
        ORIGIN,
        {**ORIGIN, "CF-Connecting-IP": "198.51.100.7", "X-Forwarded-For": "198.51.100.9"},
        {**ORIGIN, CLIENT_IP_HEADER: "not-an-ip"},
        {**ORIGIN, CLIENT_IP_HEADER: "192.0.2.1, 192.0.2.2"},
        [*ORIGIN.items(), (CLIENT_IP_HEADER, "192.0.2.1"), (CLIENT_IP_HEADER, "192.0.2.2")],
    ):
        assert (await _login(client, headers=headers, password="incorrect")).status_code == 401
    assert (await _login(client)).status_code == 429
    rows = await db.fetch("SELECT host(client_ip) AS ip, attempts FROM owner_login_limits WHERE masklen(client_ip) > 0")
    assert {row["ip"]: row["attempts"] for row in rows} == {
        "203.0.113.10": LOGIN_ATTEMPTS,
        "203.0.113.41": LOGIN_ATTEMPTS,
        "2001:db8::42": 1,
    }


async def test_global_failure_limit_is_atomic_across_ips(trusted_client_header, password_client, db):
    async def attempt(i, password="wrong"):
        return await _login(password_client, headers={**ORIGIN, CLIENT_IP_HEADER: f"192.0.2.{i}"}, password=password)

    assert (await attempt(1, PASSWORD)).status_code == 204
    for _ in range(LOGIN_ATTEMPTS):
        assert (await attempt(2)).status_code == 401
    limited = await attempt(2)
    assert limited.status_code == 429
    assert await db.fetchval("SELECT attempts FROM owner_login_limits WHERE masklen(client_ip) = 0") == LOGIN_ATTEMPTS
    # Fill all but one slot, then race two fresh IPs for it.
    await db.execute(
        "UPDATE owner_login_limits SET attempts = $1 WHERE masklen(client_ip) = 0", GLOBAL_LOGIN_ATTEMPTS - 1
    )
    results = await asyncio.gather(attempt(3), attempt(4))
    assert sorted(r.status_code for r in results) == [401, 429]
    blocked = await attempt(5, PASSWORD)
    assert blocked.status_code == 429
    assert blocked.json()["error"]["message"] == limited.json()["error"]["message"]
    assert blocked.headers["retry-after"] == "60"
    await db.execute("UPDATE owner_login_limits SET window_ends_at = now() - interval '1 second'")
    assert (await attempt(5, PASSWORD)).status_code == 204


async def test_browser_origin_checks_and_cors(password_client):
    client = password_client
    for headers in ({}, {"Origin": "null"}, {"Origin": "https://untrusted.example"}):
        assert (await _login(client, headers=headers)).status_code == 403
    preflight = await client.options(
        LOGIN,
        headers={
            "Origin": LOCAL_WEB,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == LOCAL_WEB
    assert preflight.headers["access-control-allow-credentials"] == "true"
    assert (await _login(client, headers={"Origin": LOCAL_WEB})).status_code == 204
    assert (await client.post(LOGOUT, headers={"Origin": "https://untrusted.example"})).status_code == 403
    assert (await client.get("/api/me")).status_code == 200
    assert (await client.post(LOGOUT, headers={"Origin": LOCAL_WEB})).status_code == 204


async def test_oauth_consent_needs_owner_session_but_public_oauth_and_mcp_do_not(
    password_client, make_link, make_token, other_tenant
):
    client = password_client
    link = await make_link(kind="claude", auth_mode="oauth", scopes=["kb:read"])
    foreign = await make_link(tenant_id=other_tenant, kind="claude", auth_mode="oauth", scopes=["kb:read"])
    redirect = "https://client.example.test/callback"
    registration = await client.post("/oauth/register", json={"redirect_uris": [redirect], "client_name": "Test"})
    assert registration.status_code == 201
    verifier, challenge = pkce_pair()

    async def start(public_id):
        resource = f"{PUBLIC}/mcp/l/{public_id}"
        response = await client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": registration.json()["client_id"],
                "redirect_uri": redirect,
                "resource": resource,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
        )
        assert response.status_code == 302
        assert response.headers["location"].startswith(f"{PUBLIC}/oauth/authorize?request=")
        return "/api/oauth/requests/" + query_of(response.headers["location"])["request"]

    consent = await start(link["public_id"])
    foreign_consent = await start(foreign["public_id"])
    assert (await client.get(consent)).status_code == 401
    assert (await client.post(f"{consent}/decision", json={"approve": True})).status_code == 401

    _, bearer, token_link = await make_token()
    rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "demarly_whoami", "arguments": {}}}
    headers = {"Accept": "application/json, text/event-stream"}
    path = f"/mcp/l/{token_link['public_id']}"
    assert (await client.post(path, headers=headers, json=rpc)).status_code == 401
    called = await client.post(path, headers={**headers, "Authorization": f"Bearer {bearer}"}, json=rpc)
    assert called.status_code == 200
    assert called.json()["result"]["structuredContent"]["link"]["id"] == token_link["public_id"]

    assert (await _login(client)).status_code == 204
    assert (await client.get(consent)).status_code == 200
    assert (await client.get(foreign_consent)).status_code == 404
    assert (await client.post(f"{consent}/decision", json={"approve": True})).status_code == 403
    assert (await client.post(f"{foreign_consent}/decision", headers=ORIGIN, json={"approve": True})).status_code == 404
    approved = await client.post(f"{consent}/decision", headers=ORIGIN, json={"approve": True})
    assert approved.status_code == 200
    client.cookies.clear()
    token = await client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": registration.json()["client_id"],
            "code": query_of(approved.json()["redirect_url"])["code"],
            "redirect_uri": redirect,
            "code_verifier": verifier,
            "resource": f"{PUBLIC}/mcp/l/{link['public_id']}",
        },
    )
    assert token.status_code == 200


async def test_local_mode_still_requires_direct_loopback_and_has_no_password_login(client):
    assert (await client.get("/api/me")).json()["auth_mode"] == "local"
    assert (await client.get("/api/me", headers={"CF-Ray": "tunnel-ray"})).status_code == 403
    assert (await _login(client)).status_code == 404
