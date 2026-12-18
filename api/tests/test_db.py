"""Query helpers, codecs and transactions against real Postgres."""

from __future__ import annotations

import asyncio
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest


async def test_rows_are_plain_dicts_with_native_types(db, tenant):
    row = await db.fetchrow("SELECT id, name, created_at, settings FROM tenants WHERE id = $1", tenant)
    assert type(row) is dict
    assert isinstance(row["id"], UUID)
    assert isinstance(row["created_at"], datetime) and row["created_at"].tzinfo is not None
    assert row["settings"] == {}
    assert await db.fetchrow("SELECT 1 WHERE false") is None
    assert await db.fetch("SELECT 1 WHERE false") == []
    assert await db.fetchval("SELECT 41 + 1") == 42


async def test_jsonb_round_trip_encodes_uuids_and_datetimes(db, tenant):
    marker = uuid4()
    payload = {"id": marker, "n": 1.5, "nested": {"list": [1, "two", None]}, "text": "naïve ✓", "d": Decimal("1.10")}
    job_id = await db.fetchval(
        "INSERT INTO jobs (tenant_id, kind, payload) VALUES ($1, 'test.json', $2) RETURNING id", tenant, payload
    )
    stored = await db.fetchval("SELECT payload FROM jobs WHERE id = $1", job_id)
    assert stored["id"] == str(marker)
    assert stored["nested"] == {"list": [1, "two", None]}
    assert stored["text"] == "naïve ✓"
    assert await db.fetchval("SELECT payload->>'text' FROM jobs WHERE id = $1", job_id) == "naïve ✓"


async def test_vector_round_trip_and_distance(db):
    assert await db.fetchval("SELECT $1::vector", [1.0, 2.5, -3.0]) == [1.0, 2.5, -3.0]
    assert await db.fetchval("SELECT NULL::vector") is None
    distance = await db.fetchval("SELECT $1::vector <-> $2::vector", [0.0, 0.0], [3.0, 4.0])
    assert distance == pytest.approx(5.0)


async def test_transaction_commits_and_helpers_join_it(db, tenant):
    async with db.transaction():
        assert db.in_transaction()
        await db.execute("UPDATE tenants SET name = 'inside' WHERE id = $1", tenant)
        # Another connection does not see uncommitted work.
        async with db.get_pool().acquire() as other:
            assert await other.fetchval("SELECT name FROM tenants WHERE id = $1", tenant) != "inside"
        assert await db.fetchval("SELECT name FROM tenants WHERE id = $1", tenant) == "inside"
    assert not db.in_transaction()
    assert await db.fetchval("SELECT name FROM tenants WHERE id = $1", tenant) == "inside"


async def test_transaction_rolls_back_on_error(db, tenant):
    before = await db.fetchval("SELECT name FROM tenants WHERE id = $1", tenant)
    with pytest.raises(RuntimeError):
        async with db.transaction():
            await db.execute("UPDATE tenants SET name = 'doomed' WHERE id = $1", tenant)
            raise RuntimeError("boom")
    assert await db.fetchval("SELECT name FROM tenants WHERE id = $1", tenant) == before


async def test_nested_transaction_is_a_savepoint(db, tenant):
    async with db.transaction():
        await db.execute("UPDATE tenants SET name = 'outer' WHERE id = $1", tenant)
        with pytest.raises(ValueError):
            async with db.transaction():
                await db.execute("UPDATE tenants SET name = 'inner' WHERE id = $1", tenant)
                raise ValueError("inner fails")
        assert await db.fetchval("SELECT name FROM tenants WHERE id = $1", tenant) == "outer"
    assert await db.fetchval("SELECT name FROM tenants WHERE id = $1", tenant) == "outer"


async def test_transactions_in_separate_tasks_do_not_share_a_connection(db, tenant):
    async def worker(name: str) -> str:
        async with db.transaction() as conn:
            await asyncio.sleep(0.05)
            return f"{name}:{conn.get_server_pid()}"

    a, b = await asyncio.gather(worker("a"), worker("b"))
    assert a.split(":")[1] != b.split(":")[1]


async def test_execute_count_and_rowcount(db, tenant):
    assert await db.execute_count("UPDATE tenants SET name = name WHERE id = $1", tenant) == 1
    assert await db.execute_count("UPDATE tenants SET name = name WHERE id = $1", uuid4()) == 0
    assert db.rowcount("INSERT 0 3") == 3
    assert db.rowcount("CREATE TABLE") == 0


async def test_advisory_lock_requires_transaction(db):
    with pytest.raises(RuntimeError):
        await db.advisory_xact_lock("x")


async def test_composite_foreign_key_blocks_cross_tenant_reference(db, tenant, other_tenant, make_link):
    """Defence in depth: the schema itself refuses a child row that points at another tenant's parent."""
    import asyncpg

    theirs = await make_link(tenant_id=other_tenant)
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await db.execute(
            "INSERT INTO link_tokens (tenant_id, link_id, name, token_hash) VALUES ($1, $2, 'x', 'hash-x')",
            tenant,
            theirs["id"],
        )
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await db.execute(
            "INSERT INTO agents (tenant_id, public_id, link_id, name) VALUES ($1, 'agt_x', $2, 'Mallory')",
            tenant,
            theirs["id"],
        )


async def test_schema_vocabulary_checks(db, tenant):
    import asyncpg

    with pytest.raises(asyncpg.CheckViolationError):
        await db.execute(
            "INSERT INTO agent_links (tenant_id, public_id, kind, label, scopes) "
            "VALUES ($1, 'lnk_bad', 'custom', 'x', $2)",
            tenant,
            ["kb:read", "root:everything"],
        )
    with pytest.raises(asyncpg.CheckViolationError):
        await db.execute(
            "INSERT INTO agents (tenant_id, public_id, name, status) VALUES ($1, 'agt_bad', 'A', 'sleeping')", tenant
        )
    with pytest.raises(asyncpg.CheckViolationError):
        await db.execute(
            "INSERT INTO handoffs (tenant_id, public_id, title, state) VALUES ($1, 'ho_bad', 't', 'lost')", tenant
        )


async def test_kb_records_tsvector_is_generated_and_searchable(db, tenant):
    page_id = await db.fetchval(
        "INSERT INTO kb_pages (tenant_id, public_id, slug, title) "
        "VALUES ($1, 'pg_1', 'pricing', 'Pricing') RETURNING id",
        tenant,
    )
    await db.execute(
        """
        INSERT INTO kb_records (tenant_id, page_id, citation_id, ordinal, heading, text, embedding)
        VALUES ($1, $2, 'SRC-01-P01', 1, 'Refund policy', 'Customers can request refunds within thirty days.', $3),
               ($1, $2, 'SRC-01-P02', 2, 'Shipping', 'Orders ship on weekdays.', NULL)
        """,
        tenant,
        page_id,
        [0.1, 0.2, 0.3],
    )
    hits = await db.fetch(
        """
        SELECT citation_id, embedding FROM kb_records
        WHERE tenant_id = $1 AND tsv @@ websearch_to_tsquery('english', $2)
        """,
        tenant,
        "refund",
    )
    assert [h["citation_id"] for h in hits] == ["SRC-01-P01"]
    assert hits[0]["embedding"] == pytest.approx([0.1, 0.2, 0.3])


async def test_updated_at_trigger(db, tenant):
    before = await db.fetchval("SELECT updated_at FROM tenants WHERE id = $1", tenant)
    await asyncio.sleep(0.01)
    await db.execute("UPDATE tenants SET name = 'renamed' WHERE id = $1", tenant)
    assert await db.fetchval("SELECT updated_at FROM tenants WHERE id = $1", tenant) > before


async def test_deleting_a_tenant_removes_its_rows_only(db, tenant, other_tenant, make_link):
    mine = await make_link()
    theirs = await make_link(tenant_id=other_tenant)
    await db.execute("DELETE FROM tenants WHERE id = $1", other_tenant)
    assert await db.fetchval("SELECT count(*) FROM agent_links WHERE id = $1", theirs["id"]) == 0
    assert await db.fetchval("SELECT count(*) FROM agent_links WHERE id = $1", mine["id"]) == 1
