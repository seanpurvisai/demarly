from asyncio import gather
from io import BytesIO
from zipfile import ZipFile

API = "/api/knowledge"


async def test_pages_tree_index_backlinks_revisions_and_export(client):
    parent_response = await client.post(f"{API}/pages", json={"title": "Operating Manual", "body_md": "Supply room."})
    assert parent_response.status_code == 201, parent_response.text
    parent = parent_response.json()
    child_response = await client.post(
        f"{API}/pages",
        json={
            "title": "Food Supplies",
            "parent_id": parent["id"],
            "body_md": "# Stock\n\nConsult [[Operating Manual|the guide]].\n\nSearchable shopping list.",
        },
    )
    assert child_response.status_code == 201, child_response.text
    child = child_response.json()
    child_url = f"{API}/pages/{child['id']}"
    parent_url = f"{API}/pages/{parent['id']}"
    assert (await client.get(parent_url)).json()["backlinks"] == [{"id": child["id"], "title": child["title"]}]

    duplicate = (await client.post(f"{API}/pages", json={"title": "Food Supplies"})).json()
    assert duplicate["slug"] != child["slug"]
    response = await client.put(parent_url, json={"expected_hash": parent["content_hash"], "parent_id": child["id"]})
    assert response.status_code == 400
    assert "below itself" in response.json()["error"]["message"]
    records = (await client.get(f"{child_url}/records")).json()
    assert [record["citation_id"] for record in records] == ["PG-02-P01", "PG-02-P02"]
    assert records[0]["heading"] == "Stock"

    payloads = [
        {"expected_hash": child["content_hash"], "body_md": "`[[Operating Manual]]`\n\nFresh grocery list."},
        {"expected_hash": child["content_hash"], "body_md": "Other version.", "position": 5},
    ]
    responses = await gather(*(client.put(child_url, json=body) for body in payloads))
    accepted, conflict = sorted(responses, key=lambda response: response.status_code)
    assert accepted.status_code == 200, accepted.text
    assert conflict.status_code == 409, conflict.text
    winner = accepted.json()
    assert conflict.json()["error"]["code"] == "hash_mismatch"
    assert conflict.json()["error"]["details"] == {"current_hash": winner["content_hash"]}
    assert (await client.get(parent_url)).json()["backlinks"] == []
    updated = (await client.get(f"{child_url}/records")).json()
    assert {r["id"] for r in updated}.isdisjoint(r["id"] for r in records)
    assert {r["citation_id"] for r in updated}.isdisjoint(r["citation_id"] for r in records)

    tree = (await client.get(f"{API}/tree")).json()
    index = next(row for row in tree if row["kind"] == "index")
    index_page = (await client.get(f"{API}/pages/{index['id']}")).json()
    assert f"  - [Food Supplies](/knowledge/{child['id']})" in index_page["body_md"]
    assert [row["parent_id"] for row in tree if row["id"] == child["id"]] == [parent["id"]]
    exported = await client.get(f"{API}/export")
    assert exported.headers["content-type"] == "application/zip"
    with ZipFile(BytesIO(exported.content)) as archive:
        assert set(archive.namelist()) == {"index.md", "food-supplies.md", "food-supplies-2.md", "operating-manual.md"}
        assert archive.read("food-supplies.md").decode() == winner["body_md"]
        assert "  - [Food Supplies](food-supplies.md)" in archive.read("index.md").decode()

    assert (await client.delete(parent_url)).status_code == 204
    promoted = (await client.get(child_url)).json()
    assert promoted["parent_id"] is None and promoted["content_hash"] != winner["content_hash"]
    log = (await client.get(f"{API}/log?limit=2")).json()
    assert [(entry["action"], entry["page_title"]) for entry in log] == [
        ("page.deleted", "Operating Manual"),
        ("page.updated", "Food Supplies"),
    ]


async def test_legacy_citations_survive_first_edit_without_reusing_deleted_ordinals(client, tenant, db):
    page = (await client.post(f"{API}/pages", json={"title": "Schedule", "body_md": "Monday."})).json()
    url = f"{API}/pages/{page['id']}"
    original = (await client.get(f"{url}/records")).json()[0]
    # Simulate an older installation where P02 was deleted before counters existed.
    await db.execute("DELETE FROM tenant_counters WHERE tenant_id = $1 AND name = 'kb.page.1.record'", tenant)
    revision = await client.put(url, json={"expected_hash": page["content_hash"], "body_md": "Friday.\n\nMonday."})
    assert revision.status_code == 200, revision.text
    new, retained = (await client.get(f"{url}/records")).json()
    assert retained == {**original, "ordinal": 2}
    assert new["citation_id"] != "PG-01-P02"


async def test_keyword_ranking_snippet_and_short_prefix(client, tenant):
    from demarly.features.knowledge.service import search

    for body in [
        "# Calendaring\n\nA line with the canonical appointment procedure.",
        "A line with the canonical appointment procedure.",
        "# Axial\n\nKrypton storage location.",
    ]:
        response = await client.post(f"{API}/pages", json={"title": body.splitlines()[0][:25], "body_md": body})
        assert response.status_code == 201, response.text

    response = await client.get(f"{API}/search", params={"q": 'calendaring OR "appointment procedure"', "limit": 2})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["mode"] == "keyword"
    first, second = result["hits"]
    assert first["heading"] == "Calendaring" and first["score"] > second["score"]
    assert "appointment procedure" in first["snippet"]
    assert first["match"] == "keyword"
    assert (await search(tenant, "appointment", limit=1))[0].citation_id == first["citation_id"]
    short = (await client.get(f"{API}/search", params={"q": "Ax"})).json()["hits"]
    assert short[0]["heading"] == "Axial" and "Krypton" in short[0]["snippet"]
    escaped = (await client.get(f"{API}/search", params={"q": "%"})).json()
    assert not escaped["hits"]
