"""App factory and autodiscovery.

    uv run uvicorn demarly.main:create_app --factory --port 8100

Extension points (docs/build/SPEC.md §3). Nobody edits this file to add a feature.

* `demarly/features/<name>/router.py` exports `router: APIRouter`; it is included under `/api`.
  It may also export `root_router` (included without the prefix), `setup(app)` (called once when
  the app is built) and `lifespan(app)` (an async context manager entered at startup).
* `demarly/features/<name>/tools.py` and `jobs.py` are imported so their `@mcp_tool`,
  `@job_handler` and `@recurring` decorators run.
* Every module in `demarly/adapters/` except `base` is imported so `@register_adapter` runs.
* `demarly/mcp/server.py` and `demarly/mcp/oauth` are imported when present. They may export
  `router` (included at the root, e.g. `/mcp/l/{link}` and `/.well-known/...`), `setup(app)` and
  `lifespan(app)`.

A module that does not exist is skipped. A module that exists and fails to import stops startup
with the module named. `DEMARLY_FEATURES=knowledge,mcp` limits discovery to the listed features
(plus `mcp`, `oauth`, `adapters` for the non-feature groups) while others are half-built.
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import os
import pkgutil
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

import asyncpg
from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from demarly import __version__, db, events, jobs
from demarly.auth import ensure_local_owner
from demarly.config import Settings, get_settings
from demarly.core import routes as core_routes
from demarly.errors import error_body, install_error_handlers
from demarly.ids import new_request_id
from demarly.scripts import migrate as migrations
from demarly.secrets import configured_cipher

logger = logging.getLogger("demarly.main")

FEATURE_MODULES = ("router", "tools", "jobs")
ROOT_EXTENSIONS = {"mcp": "demarly.mcp.server", "oauth": "demarly.mcp.oauth"}
_CREDENTIAL_PATHS = {"/api/auth/login", "/api/bridge/enroll", "/api/vps/redeem"}

LifespanHook = Callable[[FastAPI], AbstractAsyncContextManager[Any]]


class DiscoveryError(RuntimeError):
    """A feature, adapter or extension module exists but cannot be loaded."""


@dataclass
class Discovered:
    features: list[str] = field(default_factory=list)
    modules: list[str] = field(default_factory=list)
    api_routers: list[APIRouter] = field(default_factory=list)
    root_routers: list[APIRouter] = field(default_factory=list)
    setups: list[Callable[[FastAPI], None]] = field(default_factory=list)
    lifespans: list[LifespanHook] = field(default_factory=list)


def _exists(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except ModuleNotFoundError:
        return False
    except Exception as exc:  # the parent package failed while being imported
        raise DiscoveryError(f"Could not import the package containing {name}: {exc!r}") from exc


def _import(name: str) -> ModuleType:
    try:
        return importlib.import_module(name)
    except Exception as exc:
        raise DiscoveryError(f"Could not import {name}: {type(exc).__name__}: {exc}") from exc


def _collect_hooks(module: ModuleType, found: Discovered) -> None:
    setup = getattr(module, "setup", None)
    if callable(setup):
        found.setups.append(setup)
    lifespan = getattr(module, "lifespan", None)
    if callable(lifespan):
        found.lifespans.append(lifespan)


def _router_of(module: ModuleType, attribute: str, *, required: bool) -> APIRouter | None:
    value = getattr(module, attribute, None)
    if value is None:
        if required:
            raise DiscoveryError(f"{module.__name__} must export `{attribute}: APIRouter`")
        return None
    if not isinstance(value, APIRouter):
        raise DiscoveryError(f"{module.__name__}.{attribute} must be a fastapi.APIRouter, got {type(value).__name__}")
    return value


def discover(only: set[str] | None = None) -> Discovered:
    """Import every feature, adapter and extension module that exists. See the module docstring."""
    import demarly.adapters
    import demarly.features

    found = Discovered()

    def wanted(name: str) -> bool:
        return only is None or name in only

    # Feature packages.
    for directory in demarly.features.__path__:
        for child in sorted(Path(directory).iterdir()) if Path(directory).is_dir() else []:
            if (
                child.is_dir()
                and not (child / "__init__.py").exists()
                and any(child.glob("*.py"))
                and wanted(child.name)
            ):
                raise DiscoveryError(f"Feature directory {child} has Python files but no __init__.py")
    for info in sorted(pkgutil.iter_modules(demarly.features.__path__), key=lambda m: m.name):
        if not info.ispkg or not wanted(info.name):
            continue
        base = f"demarly.features.{info.name}"
        _import(base)
        found.features.append(info.name)
        for sub in FEATURE_MODULES:
            name = f"{base}.{sub}"
            if not _exists(name):
                continue
            module = _import(name)
            found.modules.append(name)
            if sub == "router":
                router = _router_of(module, "router", required=True)
                assert router is not None
                found.api_routers.append(router)
                root_router = _router_of(module, "root_router", required=False)
                if root_router is not None:
                    found.root_routers.append(root_router)
                _collect_hooks(module, found)

    # Adapters.
    if wanted("adapters"):
        for info in sorted(pkgutil.iter_modules(demarly.adapters.__path__), key=lambda m: m.name):
            if info.name == "base" or info.name.startswith("_"):
                continue
            name = f"demarly.adapters.{info.name}"
            _import(name)
            found.modules.append(name)

    # MCP transport and OAuth.
    for key, name in ROOT_EXTENSIONS.items():
        if not wanted(key) or not _exists(name):
            continue
        module = _import(name)
        found.modules.append(name)
        router = _router_of(module, "router", required=False)
        if router is not None:
            found.root_routers.append(router)
        _collect_hooks(module, found)

    return found


class RequestContextMiddleware:
    """Gives every request an id (`X-Request-Id`) and turns an unhandled exception into the JSON
    error shape. It sits inside the CORS middleware, so even a 500 carries CORS headers and the
    browser shows the real error. Pure ASGI: streaming responses pass through untouched."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = dict(scope.get("headers") or []).get(b"x-request-id", b"").decode("latin-1")
        request_id = (
            incoming if 0 < len(incoming) <= 64 and incoming.isascii() and incoming.isprintable() else new_request_id()
        )
        scope.setdefault("state", {})["request_id"] = request_id
        started = False
        received = 0

        async def credential_body() -> Message:
            # FastAPI reads JSON before authentication and rate limiting. Bound chunked requests too.
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > 16 * 1024:
                raise HTTPException(status_code=413, detail="Credential request is too large.")
            return message

        async def send_with_id(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                headers.setdefault("X-Request-Id", request_id)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("Referrer-Policy", "no-referrer")
                headers.setdefault("Cache-Control", "no-store")
                if scope.get("scheme") == "https" or scope["app"].state.settings.public_api_url.startswith("https://"):
                    headers.setdefault("Strict-Transport-Security", "max-age=31536000")
                # Screen responses have their own sandbox and restricted frame ancestors.
                if "content-security-policy" not in headers:
                    headers["Content-Security-Policy"] = "frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
                    headers.setdefault("X-Frame-Options", "DENY")
            await send(message)

        try:
            reader = credential_body if scope.get("path", "").rstrip("/") in _CREDENTIAL_PATHS else receive
            await self.app(scope, reader, send_with_id)
        except Exception as exc:
            logger.error("Unhandled %s on %s [%s]", type(exc).__name__, scope.get("method"), request_id)
            if started:
                raise  # headers are gone; let the server close the connection
            response = JSONResponse(
                error_body("internal_error", "Something went wrong on our side.", request_id=request_id),
                status_code=500,
            )
            await response(scope, receive, send_with_id)


async def _check_schema(app: FastAPI) -> None:
    try:
        applied = {r["name"] for r in await db.fetch("SELECT name FROM schema_migrations")}
    except Exception as exc:
        raise RuntimeError(
            "The database is not migrated. Run: uv run python -m demarly.scripts.migrate --create "
            f"(DATABASE_URL points at {migrations.database_name(app.state.settings.database_url)!r})"
        ) from exc
    pending = [name for name in app.state.migration_files if name not in applied]
    if pending:
        logger.warning("Unapplied migrations: %s. Run: uv run python -m demarly.scripts.migrate", ", ".join(pending))


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    if settings.auto_migrate:
        await migrations.migrate(settings.database_url, create=True)
    owns_pool = not db.has_pool()
    try:
        await db.init_pool(settings.database_url)
    except asyncpg.InvalidCatalogNameError as exc:
        raise RuntimeError(
            f"Database {migrations.database_name(settings.database_url)!r} does not exist. "
            "Run: uv run python -m demarly.scripts.migrate --create"
        ) from exc
    except OSError as exc:
        raise RuntimeError(
            f"Cannot reach Postgres ({exc}). Start it from the repo root with: docker compose up -d db"
        ) from exc
    owns_hub = False
    try:
        await _check_schema(app)
        if settings.auth_mode == "local":
            logger.warning(
                "AUTH_MODE=local trusts every direct loopback connection as the owner. "
                "Never put a reverse proxy or tunnel in front of it. "
                "Use AUTH_MODE=password for anything reachable from another machine."
            )
            await ensure_local_owner()
        owns_hub = not events.hub_running()
        await events.start_events(settings.database_url)
        if settings.jobs_worker:
            await jobs.start_worker()
        async with AsyncExitStack() as stack:
            for hook in app.state.discovered.lifespans:
                await stack.enter_async_context(hook(app))
            yield
    finally:
        if settings.jobs_worker:
            await jobs.stop_worker()
        if owns_hub:
            await events.stop_events()
        if owns_pool:
            await db.close_pool()


def _configure_logging(level: str) -> None:
    """uvicorn only configures its own loggers; give `demarly.*` a handler unless the host
    process (pytest, a custom logging config) already set one up."""
    package_logger = logging.getLogger("demarly")
    package_logger.setLevel(level.upper())
    if not package_logger.handlers and not logging.getLogger().handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)-8s %(name)s: %(message)s"))
        package_logger.addHandler(handler)
        package_logger.propagate = False


class ApiCorsMiddleware:
    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        exposed = ["X-Request-Id", "WWW-Authenticate", "Retry-After", "Mcp-Session-Id"]
        self.web = CORSMiddleware(
            app,
            allow_origins=settings.web_origin_list,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=exposed,
        )
        self.mcp = CORSMiddleware(
            app,
            allow_origins=settings.mcp_origin_list,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["*"],
            expose_headers=exposed,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "").removesuffix("/")
        is_mcp = path.startswith("/mcp/l/") and "/" not in path.removeprefix("/mcp/l/")
        await (self.mcp if is_mcp else self.web)(scope, receive, send)


def _bind_host() -> str:
    # Also cover direct uvicorn --factory launches. ASGI lifespan has no listener address.
    host = os.getenv("UVICORN_HOST", "127.0.0.1")
    for i, arg in enumerate(sys.argv[1:], 1):
        if arg == "--host" and i + 1 < len(sys.argv):
            host = sys.argv[i + 1]
        elif arg.startswith("--host="):
            host = arg.removeprefix("--host=")
    return host


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    settings.validate_exposure(_bind_host())
    if settings.auth_mode != "local" or settings.secrets_key:
        configured_cipher(settings)
    _configure_logging(settings.log_level)

    only = {name.strip() for name in settings.demarly_features.split(",") if name.strip()} or None
    discovered = discover(only)

    app = FastAPI(
        title="Demarly API",
        version=__version__,
        lifespan=_lifespan,
        openapi_url="/openapi.json" if settings.auth_mode == "local" or settings.expose_api_docs else None,
    )
    app.state.settings = settings
    app.state.discovered = discovered
    try:
        app.state.migration_files = [m.name for m in migrations.load_migrations(settings.migrations_dir)]
    except FileNotFoundError:
        app.state.migration_files = []

    # Last added is outermost: CORS wraps the request context, which wraps the routes.
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(ApiCorsMiddleware, settings=settings)
    install_error_handlers(app)

    app.include_router(core_routes.router, prefix="/api")
    for router in discovered.api_routers:
        app.include_router(router, prefix="/api")
    for router in discovered.root_routers:
        app.include_router(router)
    for setup in discovered.setups:
        setup(app)

    logger.info(
        "Demarly API %s: features=%s modules=%d",
        __version__,
        ",".join(discovered.features) or "none",
        len(discovered.modules),
    )
    return app
