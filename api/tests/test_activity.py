"""Activity log: rows, paging by seq, live event, tenant isolation."""

from __future__ import annotations

from uuid import uuid4

import pytest

from demarly.activity import list_activity, log_activities, log_activity
from demarly.events import subscription


async def test_log_activity_writes_a_row_and_publishes_it(db, tenant, principal, event_hub):
    entity = uuid4()
    async with subscription(tenant, ["tenant"]) as sub:
        row = await log_activity(
            tenant,
            actor_type="user",
            actor_id=principal.user_id,
            action="link.created",
            entity_type="link",
            entity_id=entity,
            details={"label": "Hermes"},
        )
        event = await sub.get(timeout=5)
    assert row["seq"] >= 1 and row["entity_id"] == str(entity) and row["details"] == {"label": "Hermes"}
    assert (event.event, event.seq) == ("activity", row["seq"])
    assert event.payload["action"] == "link.created" and event.payload["id"] == str(row["id"])

    with pytest.raises(ValueError):
        await log_activity(tenant, actor_type="robot", action="x")


async def test_activity_follows_the_callers_transaction(db, tenant, event_hub):
    async with subscription(tenant, ["tenant"]) as sub:
        with pytest.raises(RuntimeError):
            async with db.transaction():
                await log_activity(tenant, actor_type="system", action="never.happened")
                raise RuntimeError("abort")
        with pytest.raises(TimeoutError):
            await sub.get(timeout=0.2)
    assert await list_activity(tenant) == []


@pytest.mark.parametrize("size", [0, 8_000])
async def test_batch_preserves_entity_order_and_individual_notifications(db, tenant, event_hub, size):
    ids = [uuid4(), uuid4(), uuid4()]
    details = {"note": "x" * size}
    async with subscription(tenant, ["tenant"]) as sub:
        async with db.transaction():
            rows = await log_activities(
                tenant, ids, actor_type="user", action="agent.updated", entity_type="agent", details=details
            )
        events = [await sub.get(timeout=5) for _ in ids]
    assert all(e.payload["details"] == details for e in events)
    assert [row["entity_id"] for row in rows] == [str(value) for value in ids]
    assert [(e.event, e.seq, e.payload["id"]) for e in events] == [
        ("activity", row["seq"], str(row["id"])) for row in rows
    ]


async def test_paging_by_seq(db, tenant):
    rows = [await log_activity(tenant, actor_type="system", action=f"step.{i}", notify=False) for i in range(7)]
    seqs = [r["seq"] for r in rows]

    newest_first = await list_activity(tenant, limit=3)
    assert [r["seq"] for r in newest_first] == seqs[:-4:-1]
    older = await list_activity(tenant, before=newest_first[-1]["seq"], limit=3)
    assert [r["seq"] for r in older] == seqs[3:0:-1]
    catch_up = await list_activity(tenant, after=seqs[4])
    assert [r["seq"] for r in catch_up] == seqs[5:]  # oldest first when catching up
    assert await list_activity(tenant, after=seqs[-1]) == []
    assert len(await list_activity(tenant, limit=10_000)) == 7  # limit is clamped, not an error


async def test_filters(db, tenant):
    await log_activity(
        tenant, actor_type="link", action="mcp.call", entity_type="tool", entity_id="kb_search", notify=False
    )
    await log_activity(
        tenant, actor_type="link", action="mcp.call", entity_type="tool", entity_id="kb_read", notify=False
    )
    await log_activity(
        tenant, actor_type="user", action="link.created", entity_type="link", entity_id="lnk_1", notify=False
    )
    assert len(await list_activity(tenant, action_prefix="mcp.")) == 2
    assert [r["entity_id"] for r in await list_activity(tenant, entity_type="tool", entity_id="kb_read")] == ["kb_read"]
    assert len(await list_activity(tenant, entity_type="link")) == 1


async def test_activity_is_isolated_by_tenant(db, tenant, other_tenant, client):
    mine = await log_activity(tenant, actor_type="system", action="mine.only", notify=False)
    theirs = await log_activity(other_tenant, actor_type="system", action="theirs.only", notify=False)

    assert [r["action"] for r in await list_activity(tenant)] == ["mine.only"]
    assert [r["action"] for r in await list_activity(other_tenant)] == ["theirs.only"]
    assert await list_activity(tenant, after=mine["seq"]) == []  # their later row never shows up in my feed

    # The route serves the signed-in tenant only; there is no parameter that selects another one.
    body = (await client.get("/api/activity", params={"tenant_id": str(other_tenant), "after": 0})).json()
    assert [item["action"] for item in body["items"]] == ["mine.only"]
    assert theirs["seq"] not in [item["seq"] for item in body["items"]]


async def test_activity_route_pages(db, tenant, client):
    for i in range(5):
        await log_activity(tenant, actor_type="system", action=f"step.{i}", details={"i": i}, notify=False)
    first = (await client.get("/api/activity", params={"limit": 2})).json()
    assert [i["action"] for i in first["items"]] == ["step.4", "step.3"] and first["has_more"] is True
    assert set(first["items"][0]) == {
        "id", "seq", "actor_type", "actor_id", "action", "entity_type", "entity_id", "details", "created_at",
    }  # fmt: skip
    rest = (await client.get("/api/activity", params={"limit": 10, "before": first["items"][-1]["seq"]})).json()
    assert [i["action"] for i in rest["items"]] == ["step.2", "step.1", "step.0"] and rest["has_more"] is False
    newer = (await client.get("/api/activity", params={"after": rest["items"][0]["seq"]})).json()
    assert [i["action"] for i in newer["items"]] == ["step.3", "step.4"]

    bad = await client.get("/api/activity", params={"limit": 0})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "validation_error"
