"""Migration runner: idempotent, ordered, transactional, safe to run concurrently."""

from __future__ import annotations

import asyncio
import secrets
from pathlib import Path

import asyncpg
import pytest

from demarly.config import get_settings
from demarly.scripts import migrate as m


@pytest.fixture
async def scratch_dsn(database_url: str):
    """A second throwaway database for tests that migrate from scratch."""
    dsn = m.with_database(database_url, f"demarly_test_scratch_{secrets.token_hex(4)}")
    yield dsn
    await m.drop_database(dsn)


def _write(directory: Path, name: str, sql: str) -> None:
    (directory / name).write_text(sql, encoding="utf-8")


async def test_session_database_is_fully_migrated(db):
    state = await m.status()
    assert state.pending == []
    assert "0001_init.sql" in state.applied
    assert state.changed == []


async def test_second_run_applies_nothing(db):
    assert await m.migrate() == []
    count = await db.fetchval("SELECT count(*) FROM schema_migrations WHERE name = '0001_init.sql'")
    assert count == 1


async def test_create_flag_creates_database_and_real_schema_applies_twice(scratch_dsn):
    assert await m.ensure_database(scratch_dsn) is True
    assert await m.ensure_database(scratch_dsn) is False
    real = [f.name for f in m.load_migrations(get_settings().migrations_dir)]
    assert await m.migrate(scratch_dsn) == real
    assert await m.migrate(scratch_dsn, create=True) == []


async def test_concurrent_runs_apply_each_file_once(scratch_dsn, tmp_path):
    _write(tmp_path, "0001_a.sql", "CREATE TABLE a (id int PRIMARY KEY); SELECT pg_sleep(0.3);")
    _write(tmp_path, "0002_b.sql", "CREATE TABLE b (id int PRIMARY KEY);")
    await m.ensure_database(scratch_dsn)
    results = await asyncio.gather(*(m.migrate(scratch_dsn, directory=tmp_path) for _ in range(4)))
    applied = sorted(name for result in results for name in result)
    assert applied == ["0001_a.sql", "0002_b.sql"]  # every file exactly once across the four runners
    assert sum(1 for r in results if r) == 1  # and by a single runner


async def test_failed_migration_rolls_back_and_is_not_recorded(scratch_dsn, tmp_path):
    _write(tmp_path, "0001_ok.sql", "CREATE TABLE ok (id int);")
    _write(tmp_path, "0002_bad.sql", "CREATE TABLE half (id int); SELECT * FROM does_not_exist;")
    await m.ensure_database(scratch_dsn)
    with pytest.raises(m.MigrationError, match=r"0002_bad\.sql"):
        await m.migrate(scratch_dsn, directory=tmp_path)
    conn = await asyncpg.connect(scratch_dsn)
    try:
        assert await conn.fetchval("SELECT to_regclass('ok') IS NOT NULL")
        assert not await conn.fetchval("SELECT to_regclass('half') IS NOT NULL")
        assert [r["name"] for r in await conn.fetch("SELECT name FROM schema_migrations")] == ["0001_ok.sql"]
    finally:
        await conn.close()
    # Fixing the file and re-running picks up where it stopped.
    _write(tmp_path, "0002_bad.sql", "CREATE TABLE half (id int);")
    assert await m.migrate(scratch_dsn, directory=tmp_path) == ["0002_bad.sql"]


async def test_lower_numbered_file_added_later_is_still_applied(scratch_dsn, tmp_path):
    _write(tmp_path, "0200_knowledge.sql", "CREATE TABLE k (id int);")
    await m.ensure_database(scratch_dsn)
    assert await m.migrate(scratch_dsn, directory=tmp_path) == ["0200_knowledge.sql"]
    _write(tmp_path, "0100_agents.sql", "CREATE TABLE g (id int);")
    state = await m.status(scratch_dsn, directory=tmp_path)
    assert state.pending == ["0100_agents.sql"]
    assert await m.migrate(scratch_dsn, directory=tmp_path) == ["0100_agents.sql"]


async def test_edited_applied_file_is_reported_not_reapplied(scratch_dsn, tmp_path):
    _write(tmp_path, "0001_a.sql", "CREATE TABLE a (id int);")
    await m.ensure_database(scratch_dsn)
    await m.migrate(scratch_dsn, directory=tmp_path)
    _write(tmp_path, "0001_a.sql", "CREATE TABLE a (id int, extra text);")
    assert await m.migrate(scratch_dsn, directory=tmp_path) == []
    assert (await m.status(scratch_dsn, directory=tmp_path)).changed == ["0001_a.sql"]


def test_checksum_ignores_windows_line_endings(tmp_path):
    (tmp_path / "0001_a.sql").write_bytes(b"SELECT 1;\nSELECT 2;\n")
    lf = m.load_migrations(tmp_path)[0].checksum
    (tmp_path / "0001_a.sql").write_bytes(b"SELECT 1;\r\nSELECT 2;\r\n")
    assert m.load_migrations(tmp_path)[0].checksum == lf


def test_bad_file_name_is_refused(tmp_path):
    _write(tmp_path, "init.sql", "SELECT 1;")
    with pytest.raises(ValueError, match=r"0001_name\.sql"):
        m.load_migrations(tmp_path)


def test_cli_status_and_missing_database(database_url, capsys):
    assert m.main(["--status", "--database-url", database_url]) == 0
    assert "applied  0001_init.sql" in capsys.readouterr().out
    missing = m.with_database(database_url, "demarly_test_missing_db")
    assert m.main(["--database-url", missing]) == 2
    assert "--create" in capsys.readouterr().err
