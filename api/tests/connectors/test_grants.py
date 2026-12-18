"""Grants REST: the filled-in matrix, defaults, upserts, validation and isolation."""

from __future__ import annotations

from uuid import uuid4

from demarly.features.connectors import service

GRANT_KEYS = {"link_id", "resource_type", "resource_key", "mode", "tools", "explicit"}


async def test_matrix_defaults(client, connect, make_link):
    await connect("mail")
    await connect("crm")
    full = await make_link(label="Full", scopes=["kb:read", "kb:write", "connectors:read", "connectors:write"])
    reader = await make_link(label="Reader", scopes=["kb:read"])
    bare = await make_link(label="Bare", scopes=[])

    grants = (await client.get("/api/connectors/grants")).json()
    assert len(grants) == 3 * (2 + 1)
    assert all(set(g) == GRANT_KEYS for g in grants)
    index = {(g["link_id"], g["resource_type"], g["resource_key"]): g for g in grants}
    for link in (full, reader, bare):
        for toolkit in ("mail", "crm"):
            g = index[(str(link["id"]), "connector", toolkit)]
            assert (g["mode"], g["tools"], g["explicit"]) == ("read", None, False)
    assert index[(str(full["id"]), "knowledge", "all")]["mode"] == "propose"
    assert index[(str(reader["id"]), "knowledge", "all")]["mode"] == "read"
    assert index[(str(bare["id"]), "knowledge", "all")]["mode"] == "none"


async def test_put_grant_upserts_and_shows_explicit(client, connect, make_link):
    await connect("mail")
    link = await make_link()
    body = {"link_id": str(link["id"]), "resource_type": "connector", "resource_key": "mail", "mode": "read_write"}
    first = (await client.put("/api/connectors/grants", json=body)).json()
    assert first == {**body, "tools": None, "explicit": True}

    custom = {**body, "mode": "custom", "tools": ["mail_send_email"]}
    second = (await client.put("/api/connectors/grants", json=custom)).json()
    assert second["mode"] == "custom" and second["tools"] == ["MAIL_SEND_EMAIL"]
    matrix = {(g["resource_type"], g["resource_key"]): g for g in (await client.get("/api/connectors/grants")).json()}
    assert matrix[("connector", "mail")]["explicit"] and matrix[("connector", "mail")]["tools"] == ["MAIL_SEND_EMAIL"]

    knowledge = {"link_id": str(link["id"]), "resource_type": "knowledge", "resource_key": "all", "mode": "read"}
    kb = (await client.put("/api/connectors/grants", json=knowledge)).json()
    assert kb["mode"] == "read" and kb["explicit"] is True
    assert await service.knowledge_access(link["tenant_id"], link["id"], link["scopes"]) == "read"


async def test_put_grant_validation(client, connect, make_link):
    await connect("mail")
    link = await make_link()
    base = {"link_id": str(link["id"]), "resource_type": "connector", "resource_key": "mail"}
    assert (await client.put("/api/connectors/grants", json={**base, "mode": "propose"})).status_code == 400
    assert (await client.put("/api/connectors/grants", json={**base, "mode": "custom"})).status_code == 400
    res = await client.put("/api/connectors/grants", json={**base, "mode": "custom", "tools": ["CRM_LIST_DEALS"]})
    assert res.status_code == 400
    res = await client.put("/api/connectors/grants", json={**base, "resource_key": "crm", "mode": "read"})
    assert res.status_code == 404  # not connected
    kb = {"link_id": str(link["id"]), "resource_type": "knowledge", "resource_key": "all", "mode": "read_write"}
    assert (await client.put("/api/connectors/grants", json=kb)).status_code == 400
    missing = {**base, "link_id": str(uuid4()), "mode": "read"}
    assert (await client.put("/api/connectors/grants", json=missing)).status_code == 404


async def test_other_tenants_links_and_grants_are_unreachable(client, connect, make_link, other_tenant, db):
    await connect("mail")
    await connect("mail", tenant_id=other_tenant)
    theirs = await make_link(tenant_id=other_tenant)
    await service.put_grant(
        other_tenant,
        link_id=theirs["id"],
        resource_type="connector",
        resource_key="mail",
        mode="read_write",
        tools=None,
    )
    grants = (await client.get("/api/connectors/grants")).json()
    assert all(g["link_id"] != str(theirs["id"]) for g in grants)
    body = {"link_id": str(theirs["id"]), "resource_type": "connector", "resource_key": "mail", "mode": "none"}
    assert (await client.put("/api/connectors/grants", json=body)).status_code == 404
    assert (
        await db.fetchval(
            "SELECT mode FROM link_grants WHERE tenant_id = $1 AND link_id = $2", other_tenant, theirs["id"]
        )
        == "read_write"
    )
