from demarly.features.knowledge import pages, service
from demarly.features.knowledge.schemas import PageCreate


async def test_empty_graph_even_after_index_generation(client, tenant):
    await pages.ensure_index(tenant)
    assert (await client.get("/api/knowledge/graph")).json() == {"nodes": [], "edges": []}


async def test_graph_tree_wiki_resolution_and_isolation(client, principal, other_tenant):
    async def create(title, **options):
        return await service.create_page(principal.tenant_id, principal.user_id, PageCreate(title=title, **options))

    hidden = await service.create_page(other_tenant, principal.user_id, PageCreate(title="Private", body_md="quartz"))
    parent = await create("Guide book")
    child = await create(
        "Reader", parent_id=parent["id"],
        body_md=f"[[Guide  book|guide]] [[guide-book]] [[{parent['id']}]] [[{hidden['id']}]]",
    )
    duplicate = await create("Guide book")
    data = (await client.get("/api/knowledge/graph", params={"tenant_id": str(other_tenant)})).json()
    nodes = {n["id"]: n for n in data["nodes"]}
    a, b = str(parent["id"]), str(child["id"])
    assert str(hidden["id"]) not in nodes
    assert {(e["source"], e["target"], e["kind"]) for e in data["edges"]} == {(a, b, "contains"), (b, a, "link")}
    assert nodes[a]["degree"] == nodes[b]["degree"] == 2
    assert nodes[b]["record_count"] == 1
    assert nodes[str(duplicate["id"])]["degree"] == 0
    assert {n["kind"] for n in nodes.values()} == {"page", "index"}


async def test_related_sources_are_ranked_bounded_and_tenant_local(client, drain_jobs, other_tenant, principal):
    vocabulary = "turbines pressure manifold impeller"
    for i in range(5):
        response = await client.post("/api/knowledge/sources", json={"title": f"Pump {i}", "text": vocabulary})
        assert response.status_code == 201
    for i in range(5):
        await client.post("/api/knowledge/pages", json={"title": f"Other {i}", "body_md": "book"})
    await drain_jobs()
    await service.create_page(other_tenant, principal.user_id, PageCreate(title="Hidden pump", body_md=vocabulary))
    graph = (await client.get("/api/knowledge/graph")).json()
    assert graph == (await client.get("/api/knowledge/graph")).json()
    sources = [node for node in graph["nodes"] if node["kind"] == "source"]
    ids = {node["id"] for node in sources}
    assert len(ids) == 5 and max(node["degree"] for node in sources) == 3
    assert graph["edges"]
    assert all(e["kind"] == "related" and e["weight"] > 0 and {e["source"], e["target"]} <= ids for e in graph["edges"])
