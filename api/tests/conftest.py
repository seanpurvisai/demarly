"""Shared pytest fixtures (foundation-owned; feature packages add their own conftest.py below
`tests/<feature>/` rather than editing this file).

Every test session gets its own throwaway database on the Docker Postgres (port 5433), migrated
once and dropped at the end. Every row is deleted before each test, so tests never see each other's
rows and never touch a shared database. Sequences are not reset: compare `seq` values relatively.

    async def test_something(db, tenant, make_link):       # tenant: UUID of the local owner's workspace
        link = await make_link(scopes=["kb:read"])
        rows = await db.fetch("SELECT * FROM agent_links WHERE tenant_id = $1", tenant)

    async def test_route(client):                           # httpx client on the ASGI app, lifespan running
        assert (await client.get("/api/me")).status_code == 200

    async def test_isolation(tenant, other_tenant, make_link):
        theirs = await make_link(tenant_id=other_tenant)    # a row another workspace owns

All async tests and fixtures share one event loop for the session (see pyproject.toml), so the
database pool and the event listener can be reused.

Environment: TEST_DATABASE_URL overrides the server used for test databases
(default postgresql://demarly:demarly@localhost:5433/postgres; only host and credentials matter).
"""

from __future__ import annotations

import os
import secrets
import tempfile
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pytest

_SERVER_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://demarly:demarly@localhost:5433/postgres")
_TEST_DB_PREFIX = "demarly_test_"
_STALE_AFTER_SECONDS = 6 * 3600

# Decide the test database and data directory before any `demarly` module reads settings.
_TEST_DB_NAME = f"{_TEST_DB_PREFIX}{int(time.time())}_{os.getpid()}_{secrets.token_hex(3)}"
_DATA_DIR = Path(tempfile.mkdtemp(prefix="demarly-test-data-"))

from demarly.scripts import migrate as _migrate  # noqa: E402

_TEST_DSN = _migrate.with_database(_SERVER_URL, _TEST_DB_NAME)

os.environ.update(
    {
        "DEMARLY_NO_ENV_FILE": "1",  # hermetic: ignore any developer .env
        "DATABASE_URL": _TEST_DSN,
        "DATA_DIR": str(_DATA_DIR),
        "AUTH_MODE": "local",
        "SECRETS_KEY": "",
        "JOBS_WORKER": "false",  # tests run jobs with `await jobs.drain()`
        "AUTO_MIGRATE": "false",
        "ALLOW_LOCAL_AGENT_URLS": "true",
        "WEB_ORIGINS": "",
        "DEMARLY_FEATURES": os.environ.get("DEMARLY_FEATURES", ""),
        # Optional integrations are off unless a test turns one on.
        "COMPOSIO_API_KEY": "",
        "ROUTER_MODEL_BASE_URL": "",
        "ROUTER_MODEL_API_KEY": "",
        "ROUTER_MODEL": "",
        "EMBEDDINGS_BASE_URL": "",
        "EMBEDDINGS_API_KEY": "",
        "EMBEDDINGS_MODEL": "",
    }
)

from demarly import auth, events, jobs  # noqa: E402
from demarly import db as _db  # noqa: E402
from demarly.config import get_settings, reset_settings  # noqa: E402
from demarly.core import links as _links  # noqa: E402

reset_settings()


async def _drop_stale_test_databases() -> None:
    """Remove databases left behind by test sessions that crashed more than a few hours ago."""
    admin = await asyncpg.connect(_SERVER_URL)
    try:
        names = [
            r["datname"]
            for r in await admin.fetch("SELECT datname FROM pg_database WHERE datname LIKE $1", _TEST_DB_PREFIX + "%")
        ]
    finally:
        await admin.close()
    cutoff = time.time() - _STALE_AFTER_SECONDS
    for name in names:
        stamp = name.removeprefix(_TEST_DB_PREFIX).split("_", 1)[0]
        if stamp.isdigit() and int(stamp) < cutoff:
            try:
                await _migrate.drop_database(_migrate.with_database(_SERVER_URL, name))
            except Exception:
                pass


@pytest.fixture(scope="session")
def database_url() -> str:
    """DSN of this session's throwaway database."""
    return _TEST_DSN


@pytest.fixture(scope="session")
async def _database(database_url: str) -> AsyncIterator[str]:
    try:
        await _drop_stale_test_databases()
        await _migrate.migrate(database_url, create=True)
    except (OSError, asyncpg.PostgresError) as exc:
        pytest.exit(
            f"Cannot reach the test Postgres at {_SERVER_URL}: {exc!r}. Start it with `docker compose up -d db`.",
            returncode=3,
        )
    await _db.init_pool(database_url, min_size=1, max_size=10)
    try:
        yield database_url
    finally:
        await events.stop_events()
        await _db.close_pool()
        await _migrate.drop_database(database_url)


_cleanup: tuple[list[str], str] | None = None


async def _cleanup_plan() -> tuple[list[str], str]:
    """(fast DELETE statements, fallback TRUNCATE) covering every table except schema_migrations.

    Built from the catalog, so tables added by later migrations are cleaned too.
    """
    global _cleanup
    if _cleanup is None:
        rows = await _db.fetch(
            """
            SELECT c.relname AS name,
                   EXISTS (SELECT 1 FROM pg_attribute a
                           WHERE a.attrelid = c.oid AND a.attname = 'tenant_id' AND a.attnotnull
                             AND NOT a.attisdropped) AS tenant_scoped
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relname <> 'schema_migrations'
            ORDER BY c.relname
            """
        )
        # Deleting the tenants cascades to every tenant-scoped table; the few global tables follow.
        others = [r["name"] for r in rows if not r["tenant_scoped"] and r["name"] not in ("tenants", "users")]
        deletes = ['DELETE FROM "tenants"', *(f'DELETE FROM "{name}"' for name in others), 'DELETE FROM "users"']
        names = ", ".join(f'"{r["name"]}"' for r in rows)
        _cleanup = (deletes, f"TRUNCATE {names} RESTART IDENTITY CASCADE")
    return _cleanup


async def _empty_database() -> None:
    """Remove every row. A cascading DELETE touches only the rows a test created, which is far
    cheaper than truncating thirty tables (each TRUNCATE allocates new files for the table and all
    its indexes). TRUNCATE remains the fallback when a foreign key gets in the way."""
    deletes, truncate = await _cleanup_plan()
    try:
        async with _db.transaction():
            for statement in deletes:
                await _db.execute(statement)
    except asyncpg.IntegrityConstraintViolationError:
        await _db.execute(truncate)


@pytest.fixture
async def db(_database: str) -> AsyncIterator[Any]:
    """The `demarly.db` module, connected to an empty, migrated database."""
    await _empty_database()
    yield _db


@pytest.fixture
async def principal(db: Any) -> auth.Principal:
    """The local owner (created on demand), as the API sees every UI request."""
    return await auth.ensure_local_owner()


@pytest.fixture
async def tenant(principal: auth.Principal) -> UUID:
    """Tenant id of the local owner's workspace."""
    return principal.tenant_id


@pytest.fixture
def make_tenant(db: Any) -> Callable[..., Awaitable[UUID]]:
    """Factory: `tenant_id = await make_tenant(name="Other")` creates another user and workspace."""

    async def factory(name: str = "Other workspace", email: str | None = None) -> UUID:
        email = email or f"user-{secrets.token_hex(4)}@example.test"
        user_id = await db.fetchval("INSERT INTO users (email, name) VALUES ($1, $2) RETURNING id", email, name)
        return await db.fetchval(
            "INSERT INTO tenants (name, owner_user_id) VALUES ($1, $2) RETURNING id", name, user_id
        )

    return factory


@pytest.fixture
async def other_tenant(make_tenant: Callable[..., Awaitable[UUID]]) -> UUID:
    """A second workspace, for tests that prove one tenant cannot reach another's rows."""
    return await make_tenant()


@pytest.fixture
def make_link(db: Any, tenant: UUID) -> Callable[..., Awaitable[dict]]:
    """Factory: `link = await make_link(scopes=[...], kind="custom", tenant_id=other_tenant)`."""

    async def factory(
        *,
        tenant_id: UUID | None = None,
        kind: str = "custom",
        label: str = "Test link",
        scopes: list[str] | None = None,
        auth_mode: str = "token",
    ) -> dict:
        return await _links.create_link(
            tenant_id or tenant,
            kind=kind,
            label=label,
            scopes=sorted(_links.SCOPES) if scopes is None else scopes,
            auth_mode=auth_mode,
        )

    return factory


@pytest.fixture
def make_token(db: Any, make_link: Callable[..., Awaitable[dict]]) -> Callable[..., Awaitable[tuple[dict, str, dict]]]:
    """Factory: `token, plaintext, link = await make_token(link=None, scopes=None, ttl_days=90)`.
    Creates a link when none is given."""

    async def factory(
        link: dict | None = None,
        *,
        name: str = "test token",
        scopes: list[str] | None = None,
        ttl_days: int | None = 90,
    ) -> tuple[dict, str, dict]:
        link = link or await make_link()
        token, plaintext = await _links.mint_token(
            link["tenant_id"], link["id"], name=name, scopes=scopes, ttl_days=ttl_days
        )
        return token, plaintext, link

    return factory


@pytest.fixture
async def event_hub(db: Any) -> events.EventHub:
    """A running event hub (LISTEN connection). Shared by the session; started on first use."""
    hub = await events.start_events(get_settings().database_url)
    await hub.wait_connected(10)
    return hub


@pytest.fixture
async def app(db: Any, principal: auth.Principal) -> AsyncIterator[Any]:
    """The FastAPI app with its lifespan running (pool, event hub, discovery). The job worker loop
    is off; use `await jobs.drain()`."""
    from demarly.main import create_app

    application = create_app()
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(app: Any) -> AsyncIterator[httpx.AsyncClient]:
    """An httpx client that calls the app in-process. Streaming responses (SSE) are buffered by this
    transport; test those with `demarly.events.sse_events` or a real server."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        yield http


@pytest.fixture
def drain_jobs(db: Any) -> Callable[..., Awaitable[int]]:
    """`await drain_jobs()` runs every due job in the test's task and returns how many ran."""
    return jobs.drain


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    import shutil

    shutil.rmtree(_DATA_DIR, ignore_errors=True)
