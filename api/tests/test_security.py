"""Release defaults and request boundaries, using only the test database."""

import logging
import sys

import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr

from demarly.config import Settings, get_settings
from demarly.main import create_app
from demarly.mcp.oauth.clients import redirect_uri_problem
from demarly.scripts import serve
from demarly.secrets import SecretsError


@pytest.mark.parametrize("path", ["/api/auth/login", "/api/bridge/enroll", "/api/vps/redeem"])
async def test_public_credentials_are_bounded_before_json_parsing(client, path):
    async def chunks():
        yield b'{"password":"'
        yield b"x" * 16384
        pytest.fail("read past credential request limit")

    response = await client.post(path, content=chunks(), headers={"Content-Type": "application/json"})
    assert response.status_code == 413


@pytest.mark.parametrize("path", ["/oauth/register", "/oauth/token", "/oauth/revoke"])
async def test_public_oauth_reads_stop_at_limit(client, path):
    async def chunks():
        yield b"x" * 16384
        yield b"y"
        pytest.fail("read past OAuth request limit")

    response = await client.post(
        path, content=chunks(), headers={"Content-Type": "application/x-www-form-urlencoded"}
    )
    assert response.status_code == 400
    assert "too large" in response.json()["error_description"]


async def test_metadata_stops_at_limit(monkeypatch):
    from demarly.mcp.oauth import clients
    from demarly.net import safe_client

    async def chunks():
        yield b"x" * clients.MAX_METADATA_DOCUMENT_BYTES
        yield b"y"
        pytest.fail("read past OAuth metadata limit")

    def respond(request):
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(200, content=chunks())

    monkeypatch.setattr(clients, "safe_client", lambda **kw: safe_client(transport=httpx.MockTransport(respond), **kw))
    with pytest.raises(ValueError, match="document too large"):
        await clients.fetch_client_metadata("https://8.8.8.8/meta")


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.0.2.1", "127.example.org"])
def test_public_bind_requires_password(host, monkeypatch, capsys):
    serve_called = []
    monkeypatch.setattr(serve.uvicorn, "run", lambda *a, **kw: serve_called.append(kw))
    with pytest.raises(SystemExit):
        serve.main(["--host", host])
    assert not serve_called
    assert "AUTH_MODE=password" in capsys.readouterr().err
    monkeypatch.setattr(sys, "argv", ["uvicorn", "--factory", f"--host={host}"])
    with pytest.raises(ValueError, match="AUTH_MODE=password"):
        create_app()


@pytest.mark.parametrize("field", ["public_api_url", "public_web_url"])
def test_public_origin_requires_password(field):
    settings = get_settings().model_copy(update={field: "https://workspace.example.org"})
    with pytest.raises(ValueError, match="AUTH_MODE=password"):
        create_app(settings)


@pytest.mark.parametrize("field", ["web_origins", "mcp_origins"])
@pytest.mark.parametrize("origin", ["*", "null", "https://example.org:*", "https://example.org/path"])
def test_invalid_cors_allowlist(field, origin):
    with pytest.raises(ValueError):
        create_app(get_settings().model_copy(update={field: origin}))


def test_password_mode_requires_persistent_key(tmp_path):
    settings = get_settings().model_copy(update={"auth_mode": "password", "data_dir": tmp_path})
    with pytest.raises(ValueError, match="OWNER_PASSWORD"):
        create_app(settings)
    settings.owner_password = "fixture password"
    with pytest.raises(SecretsError, match="SECRETS_KEY"):
        create_app(settings)
    assert not (tmp_path / "secrets.key").exists()
    settings.secrets_key = "invalid"
    with pytest.raises(SecretsError, match="SECRETS_KEY"):
        create_app(settings)
    settings.secrets_key = Fernet.generate_key().decode()
    settings.validate_exposure("0.0.0.0")


@pytest.mark.parametrize("field", ["public_api_url", "public_web_url"])
def test_public_plaintext_rejected_even_with_hash(field):
    settings = get_settings().model_copy(
        update={
            field: "https://workspace.example.org",
            "auth_mode": "password",
            "owner_password": SecretStr("fixture password"),
        }
    )
    with pytest.raises(ValueError, match="OWNER_PASSWORD_HASH"):
        settings.validate_exposure()
    settings.owner_password_hash = SecretStr("configured")
    with pytest.raises(ValueError, match="OWNER_PASSWORD_HASH"):
        settings.validate_exposure()


@pytest.mark.parametrize(
    ("mode", "expose", "expected"), [("local", False, 200), ("password", False, 404), ("password", True, 200)]
)
async def test_docs_and_startup_warnings(db, caplog, mode, expose, expected):
    settings = get_settings().model_copy(
        update={
            "auth_mode": mode,
            "expose_api_docs": expose,
            "secrets_key": Fernet.generate_key().decode(),
            "owner_password": SecretStr("fixture password"),
            "demarly_features": "owner_auth",
        }
    )
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as http,
    ):
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert (await http.get(path)).status_code == expected
    warnings = [r.message for r in caplog.records if r.levelno == logging.WARNING]
    assert sum("reverse proxy or tunnel" in message for message in warnings) == (mode == "local")
    assert sum("plaintext OWNER_PASSWORD" in message for message in warnings) == (mode == "password")
    assert "fixture password" not in caplog.text


async def test_custom_web_origins_replace_default_and_do_not_grant_mcp(db):
    settings = get_settings().model_copy(
        update={
            "public_web_url": "http://localhost:3350/app",
            "web_origins": "http://127.0.0.1:3350",
        }
    )
    app = create_app(settings)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as http:
        for origin in ("http://localhost:3350", "http://127.0.0.1:3350", "http://localhost:3100"):
            allowed = origin != "http://localhost:3100"
            response = await http.post("/api/desk/threads", headers={"Origin": origin}, json={"title": "test"})
            assert response.status_code == (201 if allowed else 403)
            assert response.headers.get("access-control-allow-origin") == (origin if allowed else None)
            preflight = await http.options(
                "/mcp/l/foo", headers={"Origin": origin, "Access-Control-Request-Method": "POST"}
            )
            assert preflight.status_code == 400
            assert "access-control-allow-credentials" not in preflight.headers


def test_password_mode_disables_loopback_requests_by_default(monkeypatch):
    monkeypatch.delenv("ALLOW_LOCAL_AGENT_URLS")
    assert not Settings(_env_file=None, auth_mode="password").allow_local_agent_urls
    assert Settings(_env_file=None, auth_mode="local").allow_local_agent_urls


async def test_local_cross_site_write_denied_before_mutation(client, db):
    for origin in ("https://outsider.example", "null", "http://localhost:3100@untrusted.test", "http://localhost:3101"):
        response = await client.post("/api/desk/threads", headers={"Origin": origin}, json={"title": "test"})
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "owner_origin_required"
    assert not await db.fetchval("SELECT count(*) FROM threads")
    response = await client.post("/api/desk/threads", headers={"Origin": "http://localhost:3100"}, json={"title": "ok"})
    assert response.status_code == 201


@pytest.mark.parametrize(
    "uri",
    ["http://127.example.com/callback", "http://127.0.0.1.evil.test", "https://@host.test",
     "https://client.test:65536/cb", "https://one.test\\@two.test", "https://client.test/\ncb"],
)
def test_ambiguous_redirect_uri_rejected(uri):
    assert redirect_uri_problem(uri)
    assert redirect_uri_problem("http://127.0.0.2:9999/callback") is None


async def test_mcp_rejects_ambiguous_headers_before_link_activation(client, db, make_token):
    _, plaintext, link = await make_token()
    auth = ("Authorization", f"Bearer {plaintext}")
    for headers, status in [
        ([auth, auth], 401),
        ([auth, ("Origin", "http://localhost:3100"), ("Origin", "https://outsider.test")], 403),
        ([auth, ("Host", "localhost:bad")], 421),
        ([auth, ("Origin", "http://localhost:bad")], 403),
        ([auth, ("Origin", "http://localhost:3101")], 403),
    ]:
        response = await client.post(f"/mcp/l/{link['public_id']}", headers=headers, json={})
        assert response.status_code == status
    assert await db.fetchval("SELECT last_seen_at FROM agent_links WHERE id = $1", link["id"]) is None


async def test_safe_headers_and_exception_logging(app, client, caplog):
    @app.get("/test/sensitive/{capability}")
    async def crash(capability: str):
        raise RuntimeError("Bearer should-never-appear")

    with caplog.at_level(logging.ERROR):
        response = await client.get("https://localhost/test/sensitive/private-capability")
    assert response.status_code == 500
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["strict-transport-security"] == "max-age=31536000"
    for secret in ("should-never-appear", "private-capability"):
        assert secret not in response.text + caplog.text
