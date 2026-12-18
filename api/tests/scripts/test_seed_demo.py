"""The sample workspace seed (`demarly.scripts.seed_demo`) runs end to end on the current schema."""

from __future__ import annotations

import sys

import pytest

from demarly.scripts import demo_kb, seed_demo


async def test_seed_builds_the_sample_workspace(app, db, principal, make_tenant, monkeypatch):
    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    other = await make_tenant()
    seeder = seed_demo.Seeder(principal.tenant_id, principal.user_id, principal)

    await seeder.roster()
    await seeder.connectors()
    await seeder.knowledge()
    await seeder.desk()
    await seeder.finish()

    tenant = principal.tenant_id
    names = {r["name"] for r in await db.fetch("SELECT name FROM agents WHERE tenant_id = $1", tenant)}
    expected = {row[0] for row in seed_demo.ROSTER} | {row[0] for row in seed_demo.MANAGED} | {"Demarly"}
    assert names == expected
    managed = await db.fetchval("SELECT count(*) FROM managed_agents WHERE tenant_id = $1 AND state = 'ready'", tenant)
    assert managed == len(seed_demo.MANAGED)
    routines = await db.fetchval("SELECT count(*) FROM agent_routines WHERE tenant_id = $1", tenant)
    assert routines == len(seed_demo.ROUTINES)

    page_count = sum(1 + len(children) for _, _, children in demo_kb.KB)
    assert await db.fetchval("SELECT count(*) FROM kb_pages WHERE tenant_id = $1", tenant) >= page_count
    assert await db.fetchval("SELECT count(*) FROM threads WHERE tenant_id = $1", tenant) >= len(seed_demo.SCENARIOS)
    assert await db.fetchval("SELECT count(*) FROM handoffs WHERE tenant_id = $1", tenant) > 0
    assert await db.fetchval("SELECT count(*) FROM approvals WHERE tenant_id = $1 AND status = 'pending'", tenant) > 0
    assert await db.fetchval("SELECT name FROM tenants WHERE id = $1", tenant) == "Fieldnote"

    # Nothing lands in another workspace.
    for table in ("agents", "kb_pages", "threads", "handoffs", "approvals", "tenant_connections", "agent_routines"):
        assert await db.fetchval(f"SELECT count(*) FROM {table} WHERE tenant_id = $1", other) == 0, table


def test_refuses_the_shared_database(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["seed_demo", "--database", "demarly"])
    with pytest.raises(SystemExit, match="Refusing"):
        seed_demo.main()


def test_sample_data_uses_reserved_addresses_only():
    import re
    from pathlib import Path

    from demarly.features.connectors import demo_provider

    texts = [Path(m.__file__).read_text(encoding="utf-8") for m in (seed_demo, demo_kb, demo_provider)]
    for text in texts:
        for address in re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text):
            domain = address.rsplit("@", 1)[1]
            assert domain == "example.com" or domain.endswith(".example.com"), address
