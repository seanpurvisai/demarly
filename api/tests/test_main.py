"""App factory: core routes, error shape, CORS, lifespan and autodiscovery."""

from __future__ import annotations

import importlib
import secrets
import sys
import textwrap
from pathlib import Path

import httpx
import pytest
from fastapi import APIRouter

import demarly
import demarly.adapters
import demarly.features
from demarly import jobs
from demarly.adapters.base import get_adapter
from demarly.config import reset_settings
from demarly.errors import Conflict, NotFound
from demarly.main import DiscoveryError, create_app, discover
from demarly.mcp import registry
from demarly.testing import isolated_registries, make_mcp_context

# --- core routes ----------------------------------------------------------------------------


async def test_health_reports_database_and_migrations(client):
    response = await client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok" and body["version"] == demarly.__version__
    assert body["db"]["ok"] is True and body["db"]["latency_ms"] >= 0
    assert body["migrations"]["applied"] >= 1 and body["migrations"]["pending"] == []
    assert body["events"] == {"connected": True}
    assert body["jobs"]["worker"] is False  # off in tests
    assert response.headers["x-request-id"].startswith("req_")


async def test_health_is_503_when_the_database_is_unreachable(client, monkeypatch):
    async def broken(*args, **kwargs):
        raise ConnectionError("db down")

    monkeypatch.setattr("demarly.db.fetch", broken)
    response = await client.get("/api/health")
    assert response.status_code == 503
    assert response.json()["status"] == "unavailable" and response.json()["db"] == {
        "ok": False,
        "error": "ConnectionError",
    }


async def test_me_returns_principal_tenant_and_flags(client, principal, monkeypatch):
    body = (await client.get("/api/me")).json()
    assert body["user"] == {"id": str(principal.user_id), "email": principal.email, "name": "Owner"}
    assert body["tenant"]["id"] == str(principal.tenant_id) and body["tenant"]["name"] == "My workspace"
    assert body["auth_mode"] == "local"
    assert body["features"] == {"composio": False, "router_model": False, "embeddings": False, "local_agent_urls": True}
    assert body["public_api_url"] == "http://localhost:8100" and body["version"] == demarly.__version__
    assert set(body["installed"]) == {"features", "adapters", "mcp_tools", "mcp_endpoint"}

    monkeypatch.setenv("COMPOSIO_API_KEY", "ck_test")
    monkeypatch.setenv("ROUTER_MODEL_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.setenv("ROUTER_MODEL", "qwen3:4b")
    monkeypatch.setenv("EMBEDDINGS_BASE_URL", "https://api.example.com/v1")  # no model: not configured
    reset_settings()
    try:
        flags = (await client.get("/api/me")).json()["features"]
        assert flags == {"composio": True, "router_model": True, "embeddings": False, "local_agent_urls": True}
    finally:
        monkeypatch.undo()
        reset_settings()


async def test_lifespan_creates_the_owner_on_a_fresh_database(db):
    assert await db.fetchval("SELECT count(*) FROM tenants") == 0
    app = create_app()
    async with app.router.lifespan_context(app):
        assert await db.fetchval("SELECT count(*) FROM tenants") == 1
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as http:
            assert (await http.get("/api/me")).status_code == 200
    assert db.has_pool()  # the lifespan did not close a pool it did not open


# --- errors and CORS ------------------------------------------------------------------------


@pytest.fixture
def error_app(app):
    router = APIRouter()

    @router.get("/test/not-found")
    async def not_found():
        raise NotFound("Link not found.")

    @router.get("/test/conflict")
    async def conflict():
        raise Conflict("Handoff already finished.", code="handoff_finished", details={"state": "done"})

    @router.get("/test/crash")
    async def crash():
        raise RuntimeError("secret internal detail")

    @router.get("/test/number/{n}")
    async def number(n: int):
        return {"n": n}

    app.include_router(router)
    return app


async def test_one_error_shape_everywhere(error_app, client):
    not_found = await client.get("/test/not-found")
    assert not_found.status_code == 404
    assert not_found.json() == {
        "error": {"code": "not_found", "message": "Link not found.", "request_id": not_found.headers["x-request-id"]}
    }

    conflict = await client.get("/test/conflict")
    assert conflict.status_code == 409
    error = conflict.json()["error"]
    assert (error["code"], error["message"]) == ("handoff_finished", "Handoff already finished.")
    assert error["details"] == {"state": "done"} and error["request_id"]

    unknown = await client.get("/api/nope")
    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "not_found"
    wrong_method = await client.delete("/api/health")
    assert wrong_method.status_code == 405 and wrong_method.json()["error"]["code"] == "method_not_allowed"

    invalid = await client.get("/test/number/abc")
    assert invalid.status_code == 422
    error = invalid.json()["error"]
    assert error["code"] == "validation_error" and error["message"].startswith("n: ")
    assert error["details"]["issues"][0]["loc"] == ["path", "n"]


async def test_unhandled_error_is_a_json_500_without_internals_and_with_cors(error_app, client):
    response = await client.get(
        "/test/crash", headers={"Origin": "http://localhost:3100", "X-Request-Id": "req_from_client"}
    )
    assert response.status_code == 500
    assert response.json() == {
        "error": {
            "code": "internal_error",
            "message": "Something went wrong on our side.",
            "request_id": "req_from_client",
        }
    }
    assert "secret internal detail" not in response.text
    assert response.headers["x-request-id"] == "req_from_client"
    assert response.headers["access-control-allow-origin"] == "http://localhost:3100"


@pytest.mark.parametrize(
    ("origin", "allowed"),
    [
        ("http://localhost:3100", True),
        ("http://localhost:3105", False),
        ("http://127.0.0.1:5173", False),
        ("http://localhost", False),
        ("https://localhost:3100", False),
        ("http://localhost.evil.com:3100", False),
        ("http://evil.com", False),
        ("http://192.168.1.5:3100", False),
    ],
)
async def test_cors_allows_only_configured_web_origins(client, origin, allowed):
    simple = await client.get("/api/health", headers={"Origin": origin})
    preflight = await client.options(
        "/api/me",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    if allowed:
        assert simple.headers["access-control-allow-origin"] == origin
        assert simple.headers["access-control-allow-credentials"] == "true"
        assert "x-request-id" in simple.headers["access-control-expose-headers"].lower()
        assert preflight.status_code == 200 and preflight.headers["access-control-allow-origin"] == origin
    else:
        assert "access-control-allow-origin" not in simple.headers
        assert preflight.status_code == 400


async def test_web_origins_setting_adds_explicit_origins(db, principal, monkeypatch):
    monkeypatch.setenv("WEB_ORIGINS", "https://app.demarly.test, https://staging.demarly.test/")
    reset_settings()
    try:
        app = create_app()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as http:
            for origin in ("https://app.demarly.test", "https://staging.demarly.test", "http://localhost:3100"):
                response = await http.options(
                    "/api/me", headers={"Origin": origin, "Access-Control-Request-Method": "GET"}
                )
                assert response.headers.get("access-control-allow-origin") == origin
    finally:
        monkeypatch.undo()
        reset_settings()


# --- autodiscovery --------------------------------------------------------------------------


@pytest.fixture
def feature_dir(tmp_path, monkeypatch):
    """A temporary directory that is part of the `demarly.features` package for one test."""
    monkeypatch.setattr(demarly.features, "__path__", [*demarly.features.__path__, str(tmp_path)])
    importlib.invalidate_caches()
    with isolated_registries():
        yield tmp_path
    for name in [n for n in sys.modules if n.startswith("demarly.features.fake_")]:
        del sys.modules[name]
    importlib.invalidate_caches()


def _write_feature(root: Path, name: str, **files: str) -> None:
    package = root / name
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    for filename, source in files.items():
        (package / f"{filename}.py").write_text(textwrap.dedent(source), encoding="utf-8")


def _fake_name() -> str:
    return f"fake_{secrets.token_hex(4)}"


async def test_autodiscovery_picks_up_router_tool_and_job(db, principal, tenant, feature_dir):
    name = _fake_name()
    _write_feature(
        feature_dir,
        name,
        router=f"""
            from fastapi import APIRouter, Depends
            from demarly.auth import Principal, current_principal

            router = APIRouter(prefix="/{name}", tags=["{name}"])
            root_router = APIRouter()
            state = {{"setup": 0, "lifespan": "never"}}

            @router.get("/ping")
            async def ping(principal: Principal = Depends(current_principal)):
                return {{"pong": str(principal.tenant_id), **state}}

            @root_router.get("/.well-known/{name}")
            async def well_known():
                return {{"ok": True}}

            def setup(app):
                state["setup"] += 1

            from contextlib import asynccontextmanager

            @asynccontextmanager
            async def lifespan(app):
                state["lifespan"] = "running"
                yield
                state["lifespan"] = "stopped"
        """,
        tools=f"""
            from pydantic import BaseModel
            from demarly.mcp.registry import McpContext, mcp_tool

            class EchoArgs(BaseModel):
                text: str

            @mcp_tool(name="{name}_echo", scope="kb:read", description="Echo the text back.")
            async def echo(ctx: McpContext, args: EchoArgs) -> dict:
                return {{"text": args.text, "tenant": ctx.tenant_id}}
        """,
        jobs=f"""
            from demarly import db
            from demarly.jobs import Job, job_handler, recurring

            @job_handler("{name}.mark")
            async def mark(job: Job) -> None:
                await db.execute("UPDATE tenants SET name = $2 WHERE id = $1", job.tenant_id, job.payload["name"])

            @recurring("{name}.sweep", every=60)
            async def sweep() -> None: ...
        """,
    )

    app = create_app()
    assert name in app.state.discovered.features
    assert {f"demarly.features.{name}.{sub}" for sub in ("router", "tools", "jobs")} <= set(
        app.state.discovered.modules
    )
    module = sys.modules[f"demarly.features.{name}.router"]
    assert module.state == {"setup": 1, "lifespan": "never"}

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as http:
            # router: under /api, with the feature's own prefix; root_router: at the root
            ping = await http.get(f"/api/{name}/ping")
            assert ping.status_code == 200
            assert ping.json() == {"pong": str(tenant), "setup": 1, "lifespan": "running"}
            assert (await http.get(f"/.well-known/{name}")).json() == {"ok": True}
            assert (await http.get(f"/{name}/ping")).status_code == 404
            me = (await http.get("/api/me")).json()
            assert name in me["installed"]["features"] and f"{name}_echo" in me["installed"]["mcp_tools"]

        # tool: registered, scope-gated, callable
        ctx = make_mcp_context(tenant, scopes=["kb:read"])
        assert f"{name}_echo" in [t.name for t in registry.list_tools(["kb:read"])]
        assert f"{name}_echo" not in [t.name for t in registry.list_tools(["kb:write"])]
        assert await registry.call_tool(ctx, f"{name}_echo", {"text": "hi"}) == {"text": "hi", "tenant": str(tenant)}

        # job and recurring task: registered and runnable
        assert f"{name}.sweep" in jobs.registered_recurring()
        await jobs.enqueue(f"{name}.mark", {"name": "renamed by job"}, tenant_id=tenant)
        assert await jobs.drain() == 1
        assert await db.fetchval("SELECT name FROM tenants WHERE id = $1", tenant) == "renamed by job"
    assert module.state["lifespan"] == "stopped"

    # Building the app again re-uses the imported modules without duplicate-registration errors.
    assert name in create_app().state.discovered.features


async def test_feature_without_optional_modules_is_fine(feature_dir):
    name = _fake_name()
    _write_feature(feature_dir, name, service="VALUE = 1\n")  # no router, tools or jobs yet
    found = discover()
    assert name in found.features
    assert not [m for m in found.modules if name in m]


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ({"router": "import a_package_that_is_not_installed\n"}, "a_package_that_is_not_installed"),
        ({"router": "def broken(:\n"}, "SyntaxError"),
        ({"router": "x = 1\n"}, "must export `router: APIRouter`"),
        ({"router": "router = {'not': 'a router'}\n"}, "must be a fastapi.APIRouter"),
        ({"tools": "raise RuntimeError('tools exploded')\n"}, "tools exploded"),
        ({"jobs": "from demarly.jobs import nothing_like_this\n"}, "nothing_like_this"),
        (
            {
                "tools": """
                    from demarly.mcp.registry import McpContext, mcp_tool

                    @mcp_tool(name="fake_bad_scope", scope="kb:everything", description="x")
                    async def t(ctx: McpContext) -> dict: ...
                """
            },
            "unknown scope",
        ),
    ],
)
async def test_broken_feature_stops_startup_loudly(feature_dir, files, message):
    name = _fake_name()
    _write_feature(feature_dir, name, **files)
    with pytest.raises(DiscoveryError) as raised:
        create_app()
    assert f"demarly.features.{name}" in str(raised.value) and message in str(raised.value)


async def test_feature_directory_without_init_is_reported(feature_dir):
    name = _fake_name()
    (feature_dir / name).mkdir()
    (feature_dir / name / "router.py").write_text("router = None\n", encoding="utf-8")
    with pytest.raises(DiscoveryError, match=r"no __init__\.py"):
        discover()


async def test_demarly_features_setting_limits_discovery(feature_dir, monkeypatch):
    good, broken = _fake_name(), _fake_name()
    _write_feature(feature_dir, good, router="from fastapi import APIRouter\nrouter = APIRouter(prefix='/good')\n")
    _write_feature(feature_dir, broken, router="raise RuntimeError('half-built')\n")

    with pytest.raises(DiscoveryError):
        discover()
    found = discover({good})
    assert found.features == [good] and len(found.api_routers) == 1

    monkeypatch.setenv("DEMARLY_FEATURES", f"{good}, not_built_yet")
    reset_settings()
    try:
        assert create_app().state.discovered.features == [good]
    finally:
        monkeypatch.undo()
        reset_settings()


async def test_adapter_modules_and_root_extensions_are_discovered(tmp_path, monkeypatch):
    adapters_dir = tmp_path / "adapters"
    adapters_dir.mkdir()
    (adapters_dir / "fake_mailbox.py").write_text(
        textwrap.dedent(
            """
            from demarly.adapters.base import AdapterCapabilities, register_adapter

            @register_adapter
            class FakeMailbox:
                type = "openclaw_gateway"
                capabilities = AdapterCapabilities(True, False, False, False, False, True)
                def config_schema(self): return []
                async def test(self, ctx): ...
                async def dispatch(self, ctx): ...
                async def stop(self, ctx): ...
            """
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(demarly.adapters, "__path__", [*demarly.adapters.__path__, str(adapters_dir)])
    importlib.invalidate_caches()
    try:
        with isolated_registries():
            found = discover()
            assert "demarly.adapters.fake_mailbox" in found.modules
            assert "demarly.adapters.base" not in found.modules
            assert get_adapter("openclaw_gateway").capabilities.can_wake is True
            assert "demarly.adapters.fake_mailbox" not in discover({"knowledge"}).modules
    finally:
        sys.modules.pop("demarly.adapters.fake_mailbox", None)
