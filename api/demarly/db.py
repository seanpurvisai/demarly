"""asyncpg pool and query helpers. Plain SQL with `$n` parameters, rows as plain dicts.

    rows = await db.fetch("SELECT * FROM agents WHERE tenant_id = $1", tenant_id)
    row = await db.fetchrow(...)          # dict | None
    n = await db.fetchval("SELECT count(*) ...")
    await db.execute("UPDATE ...")

    async with db.transaction():
        await db.execute(...)             # the helpers join the open transaction automatically
        await events.publish(...)         # delivered on commit

Codecs: `json`/`jsonb` columns take and return Python objects; `vector` columns take and return
`list[float]`. UUID, timestamptz and numeric map to `uuid.UUID`, aware `datetime` and `Decimal`.

The open transaction is tracked per asyncio task (a context variable). Do not share one transaction
between concurrent tasks: asyncpg allows one statement at a time per connection.
"""

from __future__ import annotations

import contextvars
import json
import logging
from collections.abc import AsyncIterator, Iterable, Sequence
from contextlib import asynccontextmanager
from typing import Any

import asyncpg
from pydantic_core import to_jsonable_python

from demarly.config import get_settings

logger = logging.getLogger("demarly.db")

Row = dict[str, Any]

_pool: asyncpg.Pool | None = None
_tx_conn: contextvars.ContextVar[asyncpg.Connection | None] = contextvars.ContextVar("demarly_tx_conn", default=None)


# --------------------------------------------------------------------------------------------
# Codecs
# --------------------------------------------------------------------------------------------


def _json_encode(value: Any) -> str:
    return json.dumps(to_jsonable_python(value, fallback=str), ensure_ascii=False, separators=(",", ":"))


def _vector_encode(value: Iterable[float] | str) -> str:
    if isinstance(value, str):
        return value
    return "[" + ",".join(repr(float(x)) for x in value) + "]"


def _vector_decode(value: str) -> list[float]:
    inner = value.strip()[1:-1]
    return [float(x) for x in inner.split(",")] if inner else []


async def setup_connection(conn: asyncpg.Connection) -> None:
    """Register the codecs on a connection. Used by the pool and by standalone connections."""
    for typename in ("json", "jsonb"):
        await conn.set_type_codec(typename, encoder=_json_encode, decoder=json.loads, schema="pg_catalog")
    # The vector type lives in `public` locally and in `extensions` on Supabase. It is missing
    # until migration 0001 has run, in which case there is nothing to register yet.
    schema = await conn.fetchval(
        "SELECT n.nspname FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace WHERE t.typname = 'vector'"
    )
    if schema:
        await conn.set_type_codec(
            "vector", encoder=_vector_encode, decoder=_vector_decode, schema=schema, format="text"
        )


async def connect(dsn: str | None = None, **kwargs: Any) -> asyncpg.Connection:
    """A standalone connection with codecs (for listeners and scripts). The caller closes it."""
    conn = await asyncpg.connect(dsn or get_settings().database_url, **kwargs)
    try:
        await setup_connection(conn)
    except BaseException:
        await conn.close()
        raise
    return conn


# --------------------------------------------------------------------------------------------
# Pool lifecycle
# --------------------------------------------------------------------------------------------


async def init_pool(
    dsn: str | None = None, *, min_size: int | None = None, max_size: int | None = None
) -> asyncpg.Pool:
    """Create the process-wide pool. Calling it again while a pool is open returns that pool."""
    global _pool
    if _pool is not None:
        return _pool
    settings = get_settings()
    _pool = await asyncpg.create_pool(
        dsn or settings.database_url,
        min_size=settings.db_pool_min if min_size is None else min_size,
        max_size=settings.db_pool_max if max_size is None else max_size,
        init=setup_connection,
        command_timeout=60,
    )
    return _pool


async def close_pool() -> None:
    global _pool
    pool, _pool = _pool, None
    if pool is not None:
        await pool.close()


def has_pool() -> bool:
    return _pool is not None


def get_pool() -> asyncpg.Pool:
    if _pool is None:
        raise RuntimeError("Database pool is not initialised. Call demarly.db.init_pool() first.")
    return _pool


# --------------------------------------------------------------------------------------------
# Query helpers
# --------------------------------------------------------------------------------------------


@asynccontextmanager
async def _connection() -> AsyncIterator[asyncpg.Connection]:
    conn = _tx_conn.get()
    if conn is not None:
        yield conn
        return
    async with get_pool().acquire() as pooled:
        yield pooled


async def fetch(sql: str, *args: Any) -> list[Row]:
    async with _connection() as conn:
        return [dict(r) for r in await conn.fetch(sql, *args)]


async def fetchrow(sql: str, *args: Any) -> Row | None:
    async with _connection() as conn:
        record = await conn.fetchrow(sql, *args)
        return dict(record) if record is not None else None


async def fetchval(sql: str, *args: Any, column: int = 0) -> Any:
    async with _connection() as conn:
        return await conn.fetchval(sql, *args, column=column)


async def execute(sql: str, *args: Any) -> str:
    """Run a statement and return its status tag, e.g. `UPDATE 1`."""
    async with _connection() as conn:
        return await conn.execute(sql, *args)


async def execute_count(sql: str, *args: Any) -> int:
    """Run a statement and return the number of rows it affected."""
    return rowcount(await execute(sql, *args))


async def executemany(sql: str, args: Sequence[Sequence[Any]]) -> None:
    async with _connection() as conn:
        await conn.executemany(sql, args)


def rowcount(status: str) -> int:
    """`UPDATE 3` -> 3, `INSERT 0 1` -> 1, anything without a count -> 0."""
    tail = status.rsplit(" ", 1)[-1]
    return int(tail) if tail.isdigit() else 0


@asynccontextmanager
async def transaction(*, isolation: str | None = None) -> AsyncIterator[asyncpg.Connection]:
    """Open a transaction. The module helpers called inside the block use it.

    Nested blocks become savepoints. The block commits on exit and rolls back on any exception.
    `isolation` ("read_committed", "repeatable_read", "serializable") applies to the outermost block.
    """
    outer = _tx_conn.get()
    if outer is not None:
        async with outer.transaction():
            yield outer
        return
    async with get_pool().acquire() as conn:
        tx = conn.transaction(isolation=isolation) if isolation else conn.transaction()
        async with tx:
            token = _tx_conn.set(conn)
            try:
                yield conn
            finally:
                _tx_conn.reset(token)


def in_transaction() -> bool:
    return _tx_conn.get() is not None


async def advisory_xact_lock(key: str) -> None:
    """Serialise a critical section across processes until the current transaction ends."""
    if not in_transaction():
        raise RuntimeError("advisory_xact_lock needs an open db.transaction()")
    await execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", key)
