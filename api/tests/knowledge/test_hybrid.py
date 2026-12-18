import asyncio
import json

import pytest

from demarly.config import reset_settings

API = "/api/knowledge"


@pytest.fixture
async def embedding_endpoint(monkeypatch, request):
    calls = []
    dimension = request.param

    async def handle(reader, writer):
        try:
            raw = await reader.readuntil(b"\r\n\r\n")
            request_line, *headers = raw.decode().split("\r\n")
            headers = dict(line.lower().split(": ", 1) for line in headers if line)
            request = json.loads(await reader.readexactly(int(headers["content-length"])))
            calls.append((request_line, headers.get("authorization"), request))
            vectors = (
                [1, 0, 0] if "lighthouse" in text or "beacon" in text else [0, 1, 0] for text in request["input"]
            )
            data = json.dumps(
                {"data": [{"index": i, "embedding": v + [0] * (dimension - 3)} for i, v in enumerate(vectors)]}
            ).encode()
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n"
                b"Content-Length: %d\r\n\r\n" % len(data) + data
            )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(handle, host="127.0.0.1", port=0) as server:
        port = server.sockets[0].getsockname()[1]
        with monkeypatch.context() as env:
            env.setenv("EMBEDDINGS_BASE_URL", f"http://127.0.0.1:{port}/v1")
            env.setenv("EMBEDDINGS_MODEL", "test-model")
            env.setenv("EMBEDDINGS_API_KEY", "test-key")
            reset_settings()
            try:
                yield calls, dimension
            finally:
                reset_settings()


@pytest.mark.parametrize("embedding_endpoint", [3, 1536], indirect=True)
async def test_hybrid_search_merges_keyword_and_vector(client, drain_jobs, tenant, db, embedding_endpoint):
    calls, dimension = embedding_endpoint
    uploads = await client.post(
        f"{API}/sources",
        json={"title": "Signals", "text": "# Location\n\nA beacon on the coast.\n\nFollow the lighthouse."},
    )
    assert uploads.status_code == 201, uploads.text
    await drain_jobs()
    source = (await client.get(f"{API}/sources/{uploads.json()[0]['id']}")).json()
    assert source["status"] == "ready", source
    rows = await db.fetch(
        "SELECT embedding_model, vector_dims(embedding) AS dimensions FROM kb_records WHERE tenant_id = $1",
        tenant,
    )
    assert rows == [{"embedding_model": "test-model", "dimensions": dimension}] * 2
    hit_response = await client.get(f"{API}/search", params={"q": "lighthouse"})
    assert hit_response.status_code == 200, hit_response.text
    hits = hit_response.json()
    assert hits["mode"] == "hybrid"
    assert [hit["match"] for hit in hits["hits"]] == ["both", "vector"]
    assert "beacon" in hits["hits"][1]["text"]
    assert hits["hits"][0]["score"] > hits["hits"][1]["score"]
    assert len(calls) == 2
    assert all(call[0] == "POST /v1/embeddings HTTP/1.1" for call in calls)
    assert all(call[1] == "bearer test-key" for call in calls)
    assert (await client.get(f"{API}/stats")).json()["embeddings_enabled"]

    authored = await client.post(f"{API}/pages", json={"title": "Beacon guide", "body_md": "Old beacon note."})
    assert authored.status_code == 201, authored.text
    page = authored.json()
    revision = await client.put(
        f"{API}/pages/{page['id']}",
        json={"expected_hash": page["content_hash"], "body_md": "Current beacon note."},
    )
    assert revision.status_code == 200, revision.text
    assert await drain_jobs() == 2
    assert calls[-1][2]["input"] == ["Current beacon note."] and len(calls) == 3
    refreshed = (await client.get(f"{API}/search", params={"q": "lighthouse"})).json()["hits"]
    assert any(hit["page_id"] == page["id"] and hit["match"] == "vector" for hit in refreshed)
