from io import BytesIO
from uuid import UUID
from zipfile import ZipFile

import pytest

from demarly.auth import Principal
from demarly.features.knowledge import sources, tools
from demarly.features.knowledge.schemas import PageCreate
from demarly.features.knowledge.service import create_page
from demarly.features.knowledge.settings import get_knowledge_settings
from demarly.mcp.registry import McpToolError
from demarly.testing import make_mcp_context

API = "/api/knowledge"


async def test_agent_tools_and_proposal_decisions(client, tenant, make_link, db):
    response = await client.post(
        f"{API}/pages",
        json={"title": "How to ship", "body_md": "# Dock\n\nLoad corals\nMeasure carefully"},
    )
    assert response.status_code == 201, response.text
    page = response.json()
    link = await make_link(label="Archivist", scopes=["kb:read", "kb:write"])
    ctx = make_mcp_context(tenant, link_id=link["id"], scopes=link["scopes"])
    results = await tools.kb_search(ctx, tools.KbSearchArgs(query="corals"))
    citation = results["hits"][0]["citation_id"]
    read = await tools.kb_read(ctx, tools.KbReadArgs(page=citation))
    assert read["page"]["body_md"] == page["body_md"]
    assert read["records"][0]["citation_id"] == citation
    listed = await tools.kb_list(ctx, tools.KbListArgs())
    assert {row["slug"]: row["citation_id"] for row in listed["pages"]} == {"index": None, "how-to-ship": citation}
    assert (await tools.kb_list(ctx, tools.KbListArgs(parent=page["id"])))["pages"] == []
    for pattern, regex in (("LOAD", False), (r"load\s+corals", True)):
        matches = await tools.kb_grep(ctx, tools.KbGrepArgs(pattern=pattern, regex=regex, context=1, limit=1))
        match = matches["matches"][0]
        assert match["line_number"] == 3 and match["citation_ids"] == [citation]
        assert match["before"] == [""] and match["after"] == ["Measure carefully"]
    with pytest.raises(McpToolError, match="Invalid regular expression") as bad_regex:
        await tools.kb_grep(ctx, tools.KbGrepArgs(pattern="[", regex=True))
    assert bad_regex.value.code == "invalid_regex"

    edit = tools.KbProposeEditArgs(
        page=page["slug"],
        body_md="Load the cargo.",
        base_hash=page["content_hash"],
        summary="Clarify cargo.",
    )
    proposal = await tools.kb_propose_edit(ctx, edit)
    stale = await tools.kb_propose_edit(ctx, edit)
    pending = (await client.get(f"{API}/proposals?status=pending")).json()
    assert pending[0]["proposed_by"] == {"type": "link", "id": str(link["id"]), "label": "Archivist"}
    assert {row["id"] for row in pending} == {proposal["id"], stale["id"]}
    accepted = await client.post(f"{API}/proposals/{proposal['id']}/accept")
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "accepted"
    current = (await client.get(f"{API}/pages/{page['id']}")).json()
    assert current["updated_by"] == {"type": "link", "label": "Archivist"}
    record = (await client.get(f"{API}/pages/{page['id']}/records")).json()[0]
    assert record["citation_id"] != citation and record["text"] == edit.body_md
    with pytest.raises(McpToolError) as retired:
        await tools.kb_read(ctx, tools.KbReadArgs(citation=citation))
    assert retired.value.code == "not_found"
    conflict = await client.post(f"{API}/proposals/{stale['id']}/accept")
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "stale_proposal"
    assert (await client.get(f"{API}/proposals?status=stale")).json()[0]["id"] == stale["id"]

    new_page = tools.KbProposeEditArgs(title="Shipping costs", body_md="Set aside freight.", summary="Record costs.")
    new = await tools.kb_propose_edit(ctx, new_page)
    created = await client.post(f"{API}/proposals/{new['id']}/accept")
    assert created.json()["kind"] == "create" and created.json()["status"] == "accepted"
    assert (await client.get(f"{API}/pages/{created.json()['page_id']}")).json()["body_md"] == new_page.body_md
    reject = await tools.kb_propose_edit(ctx, new_page)
    assert (await client.post(f"{API}/proposals/{reject['id']}/reject")).json()["status"] == "rejected"
    note = await tools.kb_append_log(ctx, tools.KbAppendLogArgs(note="Reviewed the source language."))
    entry = (await client.get(f"{API}/log?limit=1")).json()[0]
    assert entry["id"] == note["id"] and entry["actor"] == {"type": "link", "label": "Archivist"}

    args = tools.KbSearchArgs(query="cargo")
    no_scopes = make_mcp_context(tenant, link_id=link["id"])
    with pytest.raises(McpToolError) as refused:
        await tools.kb_search(no_scopes, args)
    assert refused.value.code == "forbidden"
    with pytest.raises(McpToolError) as refused:
        await tools.kb_propose_edit(no_scopes, new_page)
    assert refused.value.code == "forbidden"
    await db.execute(
        """
        INSERT INTO link_grants (tenant_id, link_id, resource_type, resource_key, mode)
        VALUES ($1, $2, 'knowledge', 'all', 'read')
        """,
        tenant,
        link["id"],
    )
    assert (await tools.kb_search(ctx, args))["hits"]
    for handler, payload in ((tools.kb_propose_edit, new_page), (tools.kb_append_log, tools.KbAppendLogArgs(note="X"))):
        with pytest.raises(McpToolError, match="knowledge grant"):
            await handler(ctx, payload)
    await db.execute("UPDATE link_grants SET mode = 'none' WHERE tenant_id = $1 AND link_id = $2", tenant, link["id"])
    for handler, payload in (
        (tools.kb_search, args),
        (tools.kb_read, tools.KbReadArgs(page=page["id"])),
        (tools.kb_grep, tools.KbGrepArgs(pattern="cargo")),
        (tools.kb_list, tools.KbListArgs()),
    ):
        with pytest.raises(McpToolError, match="knowledge grant"):
            await handler(ctx, payload)


@pytest.mark.parametrize("prefix", ["PG-01", "SRC-01"])
async def test_citations_follow_passages_across_revisions(prefix, client, tenant, db, make_link, drain_jobs):
    body = "Morning collection.\n\nViolets need shade.\n\nMorning collection."
    if prefix == "SRC-01":
        upload = await client.post(f"{API}/sources", files={"files": ("Plants.md", body.encode())})
        await drain_jobs()
        page_id = (await client.get(f"{API}/sources/{upload.json()[0]['id']}")).json()["page_id"]
    else:
        page_id = (await client.post(f"{API}/pages", json={"title": "Plants", "body_md": body})).json()["id"]
    url = f"{API}/pages/{page_id}"
    link = await make_link(scopes=["kb:read", "kb:write"])
    ctx = make_mcp_context(tenant, link_id=link["id"], scopes=link["scopes"])
    before = await tools.kb_read(ctx, tools.KbReadArgs(page=page_id))
    first, violets, second = before["records"]
    citation = violets["citation_id"]
    assert citation == f"{prefix}-P02"
    await db.execute(
        "UPDATE kb_records SET embedding = $3, embedding_model = 'test' WHERE tenant_id = $1 AND id = $2",
        tenant,
        UUID(violets["id"]),
        [1, 0, 0],
    )
    proposal = await tools.kb_propose_edit(
        ctx,
        tools.KbProposeEditArgs(
            page=page_id,
            base_hash=before["page"]["content_hash"],
            summary="Add a reminder",
            body_md="Water.\n\n" + body,
        ),
    )
    accepted = await client.post(f"{API}/proposals/{proposal['id']}/accept")
    assert accepted.status_code == 200, accepted.text
    read = await tools.kb_read(ctx, tools.KbReadArgs(citation=citation))
    assert read["records"][0] == {**violets, "ordinal": 3}
    assert (await tools.kb_search(ctx, tools.KbSearchArgs(query="violets")))["hits"][0]["citation_id"] == citation
    match = (await tools.kb_grep(ctx, tools.KbGrepArgs(pattern="violets")))["matches"][0]
    assert match["line_number"] == 5 and match["citation_ids"] == [citation]
    added, *rest = (await client.get(f"{url}/records")).json()
    assert added["citation_id"] == f"{prefix}-P04"
    assert [r["id"] for r in rest] == [first["id"], violets["id"], second["id"]]

    async def revise(markdown):
        page = (await client.get(url)).json()
        result = await client.put(url, json={"expected_hash": page["content_hash"], "body_md": markdown})
        assert result.status_code == 200, result.text
        return (await client.get(f"{url}/records")).json()

    reordered = await revise("Violets need shade.\n\nMorning collection.\n\nMorning collection.")
    assert reordered == [{**violets, "ordinal": 1}, {**first, "ordinal": 2}, second]
    assert await db.fetchrow(
        "SELECT embedding, embedding_model FROM kb_records WHERE tenant_id = $1 AND id = $2",
        tenant,
        UUID(violets["id"]),
    ) == {"embedding": [1, 0, 0], "embedding_model": "test"}
    assert await revise("") == []
    fresh = await revise("Evening collection.\n\nWater.")
    assert [r["citation_id"] for r in fresh] == [f"{prefix}-P05", f"{prefix}-P06"]
    for old in (added, violets):
        with pytest.raises(McpToolError) as retired:
            await tools.kb_read(ctx, tools.KbReadArgs(citation=old["citation_id"]))
        assert retired.value.code == "not_found"


async def test_proposal_against_deleted_page_becomes_stale(client, tenant, make_link):
    page = (await client.post(f"{API}/pages", json={"title": "Soon deleted"})).json()
    link = await make_link(scopes=["kb:write"])
    ctx = make_mcp_context(tenant, link_id=link["id"], scopes=link["scopes"])
    proposal = await tools.kb_propose_edit(
        ctx,
        tools.KbProposeEditArgs(page=page["id"], base_hash=page["content_hash"], body_md="New text", summary="Edit"),
    )
    assert (await client.delete(f"{API}/pages/{page['id']}")).status_code == 204
    rejected = await client.post(f"{API}/proposals/{proposal['id']}/accept")
    assert rejected.status_code == 409 and rejected.json()["error"]["code"] == "stale_proposal"
    assert (await client.get(f"{API}/proposals?status=stale")).json()[0]["id"] == proposal["id"]


async def test_http_mirror_with_real_link_token(client, make_token, tenant, db):
    page = (await client.post(f"{API}/pages", json={"title": "Token Manual", "body_md": "harbormaster"})).json()
    citation = (await client.get(f"{API}/pages/{page['id']}/records")).json()[0]["citation_id"]
    _, token, link = await make_token(scopes=["kb:read"])
    _, wrong_scope, _ = await make_token(link, scopes=["kb:write"])
    base = f"/kb/l/{link['public_id']}"
    auth = {"Authorization": f"Bearer {token}"}
    assert (await client.get(f"{base}/llms.txt")).status_code == 401
    for path, params in (
        ("search", {"q": "harbormaster"}),
        ("list", {}),
        ("read", {"page": page["slug"]}),
        ("llms.txt", {}),
    ):
        response = await client.get(f"{base}/{path}", params=params, headers=auth)
        assert response.status_code == 200, response.text
        assert citation in response.text
        assert (
            await client.get(
                f"{base}/{path}",
                params=params,
                headers={"Authorization": f"Bearer {wrong_scope}"},
            )
        ).status_code == 403
    assert (await client.get(f"{base}/read", params={"citation": citation}, headers=auth)).json()["page"]["id"] == page[
        "id"
    ]
    assert (await client.get(f"{base}/read", headers=auth)).status_code == 400
    await db.execute(
        """
        INSERT INTO link_grants (tenant_id, link_id, resource_type, resource_key, mode)
        VALUES ($1, $2, 'knowledge', 'all', 'none')
        """,
        tenant,
        link["id"],
    )
    for name, params in (
        ("search", {"q": "harbormaster"}),
        ("list", {}),
        ("read", {"citation": citation}),
        ("llms.txt", {}),
    ):
        assert (await client.get(f"{base}/{name}", params=params, headers=auth)).status_code == 403


async def test_tenant_isolation_on_every_knowledge_surface(
    client,
    db,
    tenant,
    other_tenant,
    make_link,
    make_token,
    drain_jobs,
):
    foreign_actor = await db.fetchrow(
        "SELECT u.id, u.email FROM tenants t JOIN users u ON u.id = t.owner_user_id WHERE t.id = $1",
        other_tenant,
    )
    foreign = Principal(user_id=foreign_actor["id"], tenant_id=other_tenant, email=foreign_actor["email"])
    private = await create_page(
        foreign.tenant_id,
        foreign.user_id,
        PageCreate(title="Zinc operation", body_md="zincvermilion"),
    )
    source = (
        await sources.create_many(
            foreign.tenant_id,
            foreign.user_id,
            [sources.Original("Zinc receipt", b"zincvermilion")],
            get_knowledge_settings(),
        )
    )[0]
    await drain_jobs()
    source_page = (await sources.get(other_tenant, source["id"]))["page_id"]
    private_link = await make_link(tenant_id=other_tenant, scopes=["kb:read", "kb:write"])
    foreign_ctx = make_mcp_context(other_tenant, link_id=private_link["id"], scopes=private_link["scopes"])
    proposal = await tools.kb_propose_edit(
        foreign_ctx,
        tools.KbProposeEditArgs(
            page=str(private["id"]),
            body_md="Other body",
            summary="Zinc edits",
            base_hash=private["content_hash"],
        ),
    )
    await tools.kb_append_log(foreign_ctx, tools.KbAppendLogArgs(note="zincvermilion private"))
    _, token, link = await make_token()
    ctx = make_mcp_context(tenant, link_id=link["id"], scopes=link["scopes"])

    for path in (
        f"pages/{private['id']}",
        f"pages/{private['id']}/records",
        f"pages/{source_page}/records",
        f"sources/{source['id']}",
        f"sources/{source['id']}/download",
    ):
        assert (await client.get(f"{API}/{path}")).status_code == 404
    for path in (f"pages/{private['id']}", f"sources/{source['id']}"):
        assert (await client.delete(f"{API}/{path}")).status_code == 404
    for path in (
        f"proposals/{proposal['id']}/accept",
        f"proposals/{proposal['id']}/reject",
        f"sources/{source['id']}/retry",
    ):
        assert (await client.post(f"{API}/{path}")).status_code == 404
    assert (
        await client.post(f"{API}/pages", json={"title": "Place", "parent_id": str(private["id"])})
    ).status_code == 404
    local = (await client.post(f"{API}/pages", json={"title": "Local entry", "body_md": "[[Zinc operation]]"})).json()
    # The same display id in two workspaces must resolve independently.
    args = tools.KbReadArgs(citation="PG-01-P01")
    assert (await tools.kb_read(ctx, args))["page"]["id"] == local["id"]
    assert (await tools.kb_read(foreign_ctx, args))["page"]["id"] == str(private["id"])
    expected_hash = local["content_hash"]
    response = await client.put(
        f"{API}/pages/{local['id']}",
        json={"parent_id": str(private["id"]), "expected_hash": expected_hash},
    )
    assert response.status_code == 404
    assert (
        await client.put(
            f"{API}/pages/{private['id']}",
            json={"expected_hash": private["content_hash"], "body_md": "Cross-tenant"},
        )
    ).status_code == 404

    assert (await client.get(f"{API}/sources")).json() == []
    assert (await client.get(f"{API}/proposals")).json() == []
    assert (await client.get(f"{API}/search?q=zincvermilion")).json()["hits"] == []
    assert (await client.get(f"{API}/stats")).json() == {
        "pages": 2,
        "records": 1,
        "sources": 0,
        "embeddings_enabled": False,
    }
    assert {p["slug"] for p in (await client.get(f"{API}/tree")).json()} == {"index", "local-entry"}
    assert "zincvermilion" not in (await client.get(f"{API}/log")).text
    with ZipFile(BytesIO((await client.get(f"{API}/export")).content)) as archive:
        assert set(archive.namelist()) == {"index.md", "local-entry.md"}

    mirror = f"/kb/l/{link['public_id']}"
    headers = {"Authorization": f"Bearer {token}"}
    assert (await client.get(f"{mirror}/read", params={"page": private["slug"]}, headers=headers)).status_code == 404
    assert (
        await client.get(
            f"{mirror}/list",
            params={"parent": str(private["id"])},
            headers=headers,
        )
    ).status_code == 404
    assert "Zinc operation" not in (await client.get(f"{mirror}/llms.txt", headers=headers)).text
    assert (await client.get(f"{mirror}/search?q=zincvermilion", headers=headers)).json()["hits"] == []
    assert (await tools.kb_grep(ctx, tools.KbGrepArgs(pattern="zincvermilion")))["matches"] == []
    assert (await tools.kb_search(ctx, tools.KbSearchArgs(query="zincvermilion")))["hits"] == []
    for handler, payload in (
        (tools.kb_read, tools.KbReadArgs(page=str(private["id"]))),
        (tools.kb_list, tools.KbListArgs(parent=str(private["id"]))),
        (
            tools.kb_propose_edit,
            tools.KbProposeEditArgs(
                page=str(private["id"]),
                body_md="Body",
                summary="Edit",
                base_hash=private["content_hash"],
            ),
        ),
    ):
        with pytest.raises(McpToolError) as error:
            await handler(ctx, payload)
        assert error.value.code == "not_found"
    assert (
        await db.fetchval(
            "SELECT status FROM kb_proposals WHERE tenant_id = $1 AND id = $2",
            other_tenant,
            UUID(proposal["id"]),
        )
        == "pending"
    )
    assert (
        await db.fetchval(
            "SELECT body FROM kb_pages WHERE tenant_id = $1 AND id = $2",
            other_tenant,
            private["id"],
        )
        == "zincvermilion"
    )


async def test_citation_is_never_redirected_to_a_namesake_page(client, db, tenant, other_tenant, make_link):
    original = (await client.post(f"{API}/pages", json={"title": "Plants", "body_md": "Water weekly."})).json()
    name = "PG-01-P01"
    namesake = (await client.post(f"{API}/pages", json={"title": name, "body_md": "Other text."})).json()
    assert namesake["slug"] != name.lower()
    # Reproduce a page created before the citation namespace was reserved.
    await db.execute(
        "UPDATE kb_pages SET slug = $3 WHERE tenant_id = $1 AND id = $2", tenant, UUID(namesake["id"]), name.lower()
    )
    for workspace in (tenant, other_tenant):
        link = await make_link(tenant_id=workspace, scopes=["kb:read"])
        ctx = make_mcp_context(workspace, link_id=link["id"], scopes=link["scopes"])
        if workspace == tenant:
            found = await tools.kb_read(ctx, tools.KbReadArgs(page=name))
            assert found["page"]["id"] == original["id"]
            assert (await tools.kb_read(ctx, tools.KbReadArgs(page=namesake["id"])))["page"]["body_md"] == "Other text."
        else:
            with pytest.raises(McpToolError) as missing:
                await tools.kb_read(ctx, tools.KbReadArgs(citation=name))
            assert missing.value.code == "not_found"
