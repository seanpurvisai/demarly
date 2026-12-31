from demarly.core import links

READ_TOOLS = {"kb_grep", "kb_list", "kb_read", "kb_search"}
WRITE_TOOLS = {"kb_append_log", "kb_propose_edit"}
SCOPES = ["kb:read", "kb:write", "connectors:read", "handoffs:work"]


async def rpc(client, link, token, method, **params):
    response = await client.post(
        f"/mcp/l/{link['public_id']}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"},
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
    )
    assert response.status_code == 200, response.text
    return response.json()["result"]


async def advertised(client, link, token):
    listed = await rpc(client, link, token, "tools/list")
    whoami = await rpc(client, link, token, "tools/call", name="demarly_whoami", arguments={})
    names = [tool["name"] for tool in listed["tools"]]
    assert whoami["structuredContent"]["tools"] == names
    return set(names)


async def test_knowledge_discovery_tracks_grant_changes_per_link(client, db, make_link, make_token, other_tenant):
    link = await make_link(scopes=SCOPES)
    teammate = await make_link(scopes=SCOPES)
    foreign = await make_link(tenant_id=other_tenant, scopes=SCOPES)
    _, token, _ = await make_token(link)
    _, teammate_token, _ = await make_token(teammate)
    _, foreign_token, _ = await make_token(foreign)
    await db.execute(
        """
        INSERT INTO link_grants (tenant_id, link_id, resource_type, resource_key, mode)
        VALUES ($1, $2, 'knowledge', 'all', 'read')
        """,
        other_tenant,
        foreign["id"],
    )

    baseline = await advertised(client, link, token)
    other_tools = baseline - READ_TOOLS - WRITE_TOOLS
    assert baseline >= READ_TOOLS | WRITE_TOOLS
    assert other_tools >= {"connectors_search", "demarly_whoami", "handoff_inbox"}

    for mode, expected in (("read", READ_TOOLS), ("none", set()), ("propose", READ_TOOLS | WRITE_TOOLS)):
        response = await client.put(
            "/api/connectors/grants",
            json={"link_id": str(link["id"]), "resource_type": "knowledge", "resource_key": "all", "mode": mode},
        )
        assert response.status_code == 200, response.text
        assert await advertised(client, link, token) == other_tools | expected
        assert await advertised(client, teammate, teammate_token) == baseline
        assert await advertised(client, foreign, foreign_token) == other_tools | READ_TOOLS
        for name, arguments in (("kb_list", {}), ("kb_append_log", {"note": "Checked the inventory."})):
            call = await rpc(client, link, token, "tools/call", name=name, arguments=arguments)
            if name in expected:
                assert not call.get("isError", False)
            else:
                assert call["isError"] and call["structuredContent"]["error"]["code"] == "forbidden"


async def test_knowledge_discovery_intersects_custom_grant_with_effective_scopes(client, db, make_link, make_token):
    link = await make_link(scopes=SCOPES)
    _, token, _ = await make_token(link)
    _, read_token, _ = await make_token(link, scopes=["kb:read"])
    read_baseline = await advertised(client, link, read_token)
    assert read_baseline >= READ_TOOLS | {"demarly_whoami"}
    read_without_knowledge = read_baseline - READ_TOOLS
    await db.execute(
        """
        INSERT INTO link_grants (tenant_id, link_id, resource_type, resource_key, mode, tools)
        VALUES ($1, $2, 'knowledge', 'all', 'custom', $3)
        """,
        link["tenant_id"],
        link["id"],
        ["kb_list", "kb_append_log"],
    )

    baseline = await advertised(client, link, token)
    assert baseline & (READ_TOOLS | WRITE_TOOLS) == {"kb_list", "kb_append_log"}
    assert await advertised(client, link, read_token) == read_without_knowledge | {"kb_list"}

    await links.update_link(link["tenant_id"], link["id"], scopes=["kb:write", "connectors:read", "handoffs:work"])
    assert await advertised(client, link, token) == baseline - {"kb_list"}
    assert await advertised(client, link, read_token) == read_without_knowledge

    await db.execute(
        "UPDATE link_grants SET mode = 'read_write' WHERE tenant_id = $1 AND link_id = $2",
        link["tenant_id"],
        link["id"],
    )
    assert await advertised(client, link, token) == (baseline - {"kb_list"}) | WRITE_TOOLS
