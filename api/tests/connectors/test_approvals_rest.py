"""Approvals REST (API-wave1 §3), expiry and tenant isolation."""

from __future__ import annotations

from uuid import UUID, uuid4

from demarly.features.connectors import approvals
from demarly.features.connectors.tools import ExecuteArgs, connectors_execute

APPROVAL_KEYS = {
    "id",
    "public_id",
    "kind",
    "title",
    "summary",
    "payload",
    "status",
    "result",
    "error",
    "link_id",
    "link_label",
    "agent_id",
    "handoff_id",
    "created_at",
    "decided_at",
}
SEND = {"to": "sam@contoso.example", "subject": "Pilot", "body": "Let's talk."}


async def _pending(connect, make_link, ctx_for, grant) -> dict:
    await connect("mail")
    link = await make_link(label="Hermes")
    await grant(link, "mail", "read_write")
    return await connectors_execute(ctx_for(link), ExecuteArgs(tool="MAIL_SEND_EMAIL", arguments=SEND))


async def test_list_get_approve_shapes(client, connect, make_link, ctx_for, grant):
    pending = await _pending(connect, make_link, ctx_for, grant)
    listed = (await client.get("/api/approvals")).json()
    assert len(listed) == 1
    item = listed[0]
    assert set(item) >= APPROVAL_KEYS
    assert item["public_id"] == pending["request_id"] and item["status"] == "pending"
    assert item["kind"] == "connector_write" and item["link_label"] == "Hermes"
    assert item["payload"]["toolkit"] == "mail" and item["payload"]["arguments"] == SEND
    assert (await client.get("/api/approvals?status=pending")).json()[0]["id"] == item["id"]
    assert (await client.get("/api/approvals?status=executed")).json() == []
    assert (await client.get("/api/approvals?status=bogus")).status_code == 400
    assert (await client.get(f"/api/approvals/{item['id']}")).json()["id"] == item["id"]

    approved = await client.post(f"/api/approvals/{item['id']}/approve")
    assert approved.status_code == 200
    body = approved.json()
    assert body["status"] == "executed" and body["result"]["data"]["status"] == "sent" and body["decided_at"]
    again = await client.post(f"/api/approvals/{item['id']}/reject")
    assert again.status_code == 409 and again.json()["error"]["code"] == "already_decided"


async def test_reject_route(client, connect, make_link, ctx_for, grant):
    await _pending(connect, make_link, ctx_for, grant)
    [item] = (await client.get("/api/approvals")).json()
    body = (await client.post(f"/api/approvals/{item['id']}/reject")).json()
    assert body["status"] == "rejected" and body["result"] is None


async def test_newest_first(client, connect, make_link, ctx_for, grant, tenant):
    await _pending(connect, make_link, ctx_for, grant)
    second = await approvals.create_approval(
        tenant, kind="connector_request", title="Connect Slack", payload={"toolkit": "slack"}
    )
    listed = (await client.get("/api/approvals")).json()
    assert listed[0]["id"] == second["id"]


async def test_expiry(client, connect, make_link, ctx_for, grant, tenant, db, principal):
    await _pending(connect, make_link, ctx_for, grant)
    [item] = (await client.get("/api/approvals")).json()
    await db.execute("UPDATE approvals SET expires_at = now() - interval '1 minute' WHERE id = $1", UUID(item["id"]))
    assert await approvals.list_pending(tenant) == []
    res = await client.post(f"/api/approvals/{item['id']}/approve")
    assert res.status_code == 409 and res.json()["error"]["code"] == "approval_expired"
    assert (await client.get(f"/api/approvals/{item['id']}")).json()["status"] == "expired"

    other = await approvals.create_approval(tenant, kind="connector_request", title="x", payload={})
    await db.execute("UPDATE approvals SET expires_at = now() - interval '1 minute' WHERE id = $1", UUID(other["id"]))
    assert await approvals.expire_overdue(None) == 1
    assert (await approvals.get_approval(tenant, UUID(other["id"])))["status"] == "expired"


async def test_other_tenants_approval_is_unreachable(client, other_tenant, db):
    theirs = await approvals.create_approval(
        other_tenant, kind="connector_request", title="Connect X", payload={"toolkit": "x"}
    )
    assert (await client.get("/api/approvals")).json() == []
    assert (await client.get(f"/api/approvals/{theirs['id']}")).status_code == 404
    assert (await client.post(f"/api/approvals/{theirs['id']}/approve")).status_code == 404
    assert (await client.post(f"/api/approvals/{theirs['id']}/reject")).status_code == 404
    assert (await client.get(f"/api/approvals/{uuid4()}")).status_code == 404
    status = await db.fetchval("SELECT status FROM approvals WHERE id = $1", UUID(theirs["id"]))
    assert status == "pending"
