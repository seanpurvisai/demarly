"""Migration runner.

    uv run python -m demarly.scripts.migrate            # apply pending files from db/migrations
    uv run python -m demarly.scripts.migrate --create   # create the database first if it is missing
    uv run python -m demarly.scripts.migrate --status   # list applied and pending files

Files are applied in filename order, each inside its own transaction together with its row in
`schema_migrations`. A file not yet applied is run even when later numbers already are, because
packages own separate number ranges. A session-level advisory lock makes concurrent runs safe:
the second runner waits, then finds nothing to do.

A file whose first lines contain `-- migrate:no-transaction` runs outside a transaction
(needed for `CREATE INDEX CONCURRENTLY`); such a file must be idempotent.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import logging
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

import asyncpg

from demarly.config import get_settings

logger = logging.getLogger("demarly.migrate")

_LOCK_KEY = 0x44454D41524C59  # "DEMARLY"
_FILENAME = re.compile(r"^\d{4}_[a-z0-9_]+\.sql$")
_DB_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
_NO_TX_MARKER = "-- migrate:no-transaction"


@dataclass(frozen=True)
class MigrationFile:
    name: str
    path: Path
    sql: str
    checksum: str

    @property
    def transactional(self) -> bool:
        head = "\n".join(self.sql.splitlines()[:10])
        return _NO_TX_MARKER not in head


@dataclass(frozen=True)
class MigrationStatus:
    applied: list[str]
    pending: list[str]
    changed: list[str]  # applied files whose content no longer matches the recorded checksum


def database_name(dsn: str) -> str:
    name = unquote(urlsplit(dsn).path.lstrip("/"))
    if not name:
        raise ValueError("DATABASE_URL has no database name")
    return name


def with_database(dsn: str, name: str) -> str:
    parts = urlsplit(dsn)
    return urlunsplit((parts.scheme, parts.netloc, "/" + name, parts.query, parts.fragment))


def _quote_ident(name: str) -> str:
    if not _DB_NAME.match(name):
        raise ValueError(f"unsafe database name: {name!r}")
    return '"' + name + '"'


def load_migrations(directory: Path | None = None) -> list[MigrationFile]:
    directory = directory or get_settings().migrations_dir
    if not directory.is_dir():
        raise FileNotFoundError(f"migrations directory not found: {directory}")
    files: list[MigrationFile] = []
    for path in sorted(directory.glob("*.sql"), key=lambda p: p.name):
        if not _FILENAME.match(path.name):
            raise ValueError(f"migration file name must look like 0001_name.sql: {path.name}")
        # Normalise newlines so a CRLF checkout on Windows hashes the same as LF.
        sql = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        files.append(MigrationFile(path.name, path, sql, hashlib.sha256(sql.encode("utf-8")).hexdigest()))
    return files


async def ensure_database(dsn: str) -> bool:
    """Create the database named in `dsn` if it does not exist. Returns True when it was created."""
    name = database_name(dsn)
    admin = await asyncpg.connect(with_database(dsn, "postgres"))
    try:
        if await admin.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name):
            return False
        try:
            # template0: never has sessions attached, so parallel creates do not block each other.
            await admin.execute(f"CREATE DATABASE {_quote_ident(name)} TEMPLATE template0 ENCODING 'UTF8'")
        except (asyncpg.DuplicateDatabaseError, asyncpg.UniqueViolationError):
            return False  # another runner created it between the check and the create
        return True
    finally:
        await admin.close()


async def drop_database(dsn: str) -> None:
    """Drop the database named in `dsn`, closing any sessions still attached to it."""
    name = database_name(dsn)
    admin = await asyncpg.connect(with_database(dsn, "postgres"))
    try:
        await admin.execute(f"DROP DATABASE IF EXISTS {_quote_ident(name)} WITH (FORCE)")
    finally:
        await admin.close()


async def _ensure_table(conn: asyncpg.Connection) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            name        text PRIMARY KEY,
            checksum    text NOT NULL,
            applied_at  timestamptz NOT NULL DEFAULT now()
        )
        """
    )


async def _applied(conn: asyncpg.Connection) -> dict[str, str]:
    exists = await conn.fetchval("SELECT to_regclass('schema_migrations') IS NOT NULL")
    if not exists:
        return {}
    return {r["name"]: r["checksum"] for r in await conn.fetch("SELECT name, checksum FROM schema_migrations")}


async def status(dsn: str | None = None, *, directory: Path | None = None) -> MigrationStatus:
    dsn = dsn or get_settings().database_url
    files = load_migrations(directory)
    conn = await asyncpg.connect(dsn)
    try:
        applied = await _applied(conn)
    finally:
        await conn.close()
    return MigrationStatus(
        applied=sorted(applied),
        pending=[f.name for f in files if f.name not in applied],
        changed=[f.name for f in files if f.name in applied and applied[f.name] != f.checksum],
    )


async def migrate(dsn: str | None = None, *, directory: Path | None = None, create: bool = False) -> list[str]:
    """Apply every pending migration. Returns the names applied by this call."""
    dsn = dsn or get_settings().database_url
    files = load_migrations(directory)
    if create:
        await ensure_database(dsn)
    conn = await asyncpg.connect(dsn)
    done: list[str] = []
    try:
        # Session-level lock: held across the per-file transactions, released in `finally`
        # (or by the server if this process dies).
        await conn.execute("SELECT pg_advisory_lock($1)", _LOCK_KEY)
        try:
            await _ensure_table(conn)
            applied = await _applied(conn)
            for file in files:
                if file.name in applied:
                    if applied[file.name] != file.checksum:
                        logger.warning(
                            "%s changed after it was applied. Applied migrations must not be edited; "
                            "add a new file instead.",
                            file.name,
                        )
                    continue
                logger.info("applying %s", file.name)
                record = "INSERT INTO schema_migrations (name, checksum) VALUES ($1, $2)"
                try:
                    if file.transactional:
                        async with conn.transaction():
                            await conn.execute(file.sql)
                            await conn.execute(record, file.name, file.checksum)
                    else:
                        await conn.execute(file.sql)
                        await conn.execute(record, file.name, file.checksum)
                except asyncpg.PostgresError as exc:
                    raise MigrationError(file.name, exc) from exc
                done.append(file.name)
        finally:
            await conn.execute("SELECT pg_advisory_unlock($1)", _LOCK_KEY)
    finally:
        await conn.close()
    return done


class MigrationError(RuntimeError):
    def __init__(self, name: str, cause: BaseException) -> None:
        position = getattr(cause, "position", None)
        where = f" (at character {position})" if position else ""
        super().__init__(f"migration {name} failed{where}: {cause}")
        self.name = name


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="demarly.scripts.migrate", description="Apply database migrations.")
    parser.add_argument("--create", action="store_true", help="create the database if it does not exist")
    parser.add_argument("--status", action="store_true", help="show applied and pending migrations, change nothing")
    parser.add_argument("--database-url", default=None, help="override DATABASE_URL")
    parser.add_argument("--dir", default=None, type=Path, help="migrations directory (default: db/migrations)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    dsn = args.database_url or get_settings().database_url
    target = f"{urlsplit(dsn).hostname}:{urlsplit(dsn).port or 5432}/{database_name(dsn)}"

    try:
        if args.status:
            state = asyncio.run(status(dsn, directory=args.dir))
            print(f"database {target}")
            for name in state.applied:
                print(f"  applied  {name}" + ("  (file changed since)" if name in state.changed else ""))
            for name in state.pending:
                print(f"  pending  {name}")
            return 0
        applied = asyncio.run(migrate(dsn, directory=args.dir, create=args.create))
    except asyncpg.InvalidCatalogNameError:
        print(f"database {target} does not exist. Re-run with --create.", file=sys.stderr)
        return 2
    except (MigrationError, ValueError, FileNotFoundError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if applied:
        print(f"database {target}: applied {len(applied)} migration(s): {', '.join(applied)}")
    else:
        print(f"database {target}: up to date")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
