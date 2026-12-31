from io import BytesIO
from uuid import UUID
from zipfile import ZipFile

import pytest

from demarly.errors import NotFound
from demarly.events import subscription
from demarly.features.knowledge import sources
from demarly.jobs import run_recurring
from demarly.storage import get_blob_store

API = "/api/knowledge"


def generated_docx() -> bytes:
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>",
        )
        archive.writestr(
            "_rels/.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
            'officeDocument" Target="word/document.xml"/></Relationships>',
        )
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>Word coriander</w:t></w:r></w:p></w:body></w:document>",
        )
    return data.getvalue()


def generated_pdf() -> bytes:
    text = b"BT /F1 12 Tf 20 120 Td (PDF coriander) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(text), text),
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for num, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(b"%d 0 obj\n%s\nendobj\n" % (num, obj))
    xref = len(pdf)
    pdf.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets:
        pdf.extend(b"%010d 00000 n \n" % offset)
    pdf.extend(b"trailer << /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref)
    return bytes(pdf)


async def test_upload_converts_all_formats_and_preserves_originals(client, drain_jobs, tenant, db):
    files = {
        "Recipes.md": b"# Kitchen\n\nFirst coriander.\n\n## Stews\n\nSecond paragraph.",
        "Notes.txt": b"Text coriander.",
        "Report.docx": generated_docx(),
        "Report.pdf": generated_pdf(),
        "List.html": b"<h1>HTML</h1><p>HTML coriander</p>",
        "List.csv": b"item,amount\ncoriander,3\n",
    }
    async with subscription(tenant, ["tenant"]) as sub:
        response = await client.post(
            f"{API}/sources",
            files=[("files", (name, contents)) for name, contents in files.items()],
        )
        assert response.status_code == 201, response.text
        uploaded = response.json()
        assert [row["status"] for row in uploaded] == ["pending"] * len(files)
        await drain_jobs()
        event_statuses = []
        while len(event_statuses) < 3:
            event = await sub.get(timeout=3)
            assert event is not None
            if event.event == "kb.source" and event.payload["source"]["id"] == uploaded[0]["id"]:
                event_statuses.append(event.payload["source"]["status"])
        assert event_statuses == ["pending", "processing", "ready"]
    for created in uploaded:
        row = (await client.get(f"{API}/sources/{created['id']}")).json()
        assert row["status"] == "ready", row
        assert row["error"] is None
        assert row["bytes"] == len(files[row["filename"]])
        page_response = await client.get(f"{API}/pages/{row['page_id']}")
        assert page_response.json()["kind"] == "source"
        assert "coriander" in page_response.json()["body_md"]
        downloaded = await client.get(f"{API}/sources/{row['id']}/download")
        assert downloaded.content == files[row["filename"]]
        assert downloaded.headers["content-disposition"].startswith("attachment;")

    source = (await client.get(f"{API}/sources/{uploaded[0]['id']}")).json()
    records_url = f"{API}/pages/{source['page_id']}/records"
    before = (await client.get(records_url)).json()
    assert [(r["citation_id"], r["heading"]) for r in before] == [
        ("SRC-01-P01", "Kitchen"),
        ("SRC-01-P02", "Kitchen / Stews"),
    ]
    content_hash = (await client.get(f"{API}/pages/{source['page_id']}")).json()["content_hash"]
    retry_url = f"{API}/sources/{source['id']}/retry"
    assert (await client.post(retry_url)).json()["status"] == "pending"
    assert (await client.post(retry_url)).json()["status"] == "pending"
    assert await drain_jobs() == 1
    assert (await client.get(records_url)).json() == before
    assert (await client.get(f"{API}/pages/{source['page_id']}")).json()["content_hash"] != content_hash
    row = await db.fetchrow(
        "SELECT blob_key FROM kb_sources WHERE tenant_id = $1 AND id = $2", tenant, UUID(source["id"])
    )
    assert (await client.delete(f"{API}/sources/{source['id']}")).status_code == 204
    assert (await client.get(records_url)).status_code == 404
    assert (await client.get(f"{API}/sources/{source['id']}/download")).status_code == 404
    assert not await get_blob_store().exists(tenant, row["blob_key"])
    await drain_jobs()


async def test_pasted_source_failed_conversion_and_upload_limits(client, drain_jobs, monkeypatch):
    paste = {"title": "Pasted original", "text": "Café\r\n\r\nunadulterated"}
    uploaded = await client.post(f"{API}/sources", json=paste)
    assert uploaded.status_code == 201, uploaded.text
    row = uploaded.json()[0]
    assert row["filename"] is None
    broken = await client.post(f"{API}/sources", files={"files": ("broken.docx", b"malformed")})
    await drain_jobs()
    row = (await client.get(f"{API}/sources/{row['id']}")).json()
    assert row["status"] == "ready"
    fetched = await client.get(f"{API}/sources/{row['id']}/download")
    assert fetched.content == paste["text"].encode()
    failed = (await client.get(f"{API}/sources/{broken.json()[0]['id']}")).json()
    assert failed["status"] == "failed"
    assert "Could not convert this .docx" in failed["error"]
    assert failed["page_id"] is None

    monkeypatch.setenv("KB_MAX_FILE_BYTES", "10")
    large = await client.post(f"{API}/sources", files={"files": ("large.md", b"0" * 11)})
    assert large.status_code == 413
    unsupported = await client.post(f"{API}/sources", files={"files": ("unknown.exe", b"data")})
    assert unsupported.status_code == 415
    assert ".pdf" in unsupported.json()["error"]["message"]
    monkeypatch.setenv("KB_ALLOWED_EXTENSIONS", "md")
    assert (await client.post(f"{API}/sources", files={"files": ("disabled.txt", b"data")})).status_code == 415


async def test_office_formats(client, drain_jobs):
    pptx = pytest.importorskip("pptx")
    openpyxl = pytest.importorskip("openpyxl")
    ppt = pptx.Presentation()
    slide = ppt.slides.add_slide(ppt.slide_layouts[0])
    slide.shapes.title.text = "Presentation coriander"
    ppt_file = BytesIO()
    ppt.save(ppt_file)
    book = openpyxl.Workbook()
    book.active.append(["ingredient"])
    book.active.append(["Spreadsheet coriander"])
    xlsx_file = BytesIO()
    book.save(xlsx_file)
    response = await client.post(
        f"{API}/sources",
        files=[
            ("files", ("Slide.pptx", ppt_file.getvalue())),
            ("files", ("Sheet.xlsx", xlsx_file.getvalue())),
        ],
    )
    assert response.status_code == 201, response.text
    await drain_jobs()
    for source in response.json():
        row = (await client.get(f"{API}/sources/{source['id']}")).json()
        assert row["status"] == "ready", row
        page = (await client.get(f"{API}/pages/{row['page_id']}")).json()
        assert "coriander" in page["body_md"]


async def test_exhausted_worker_job_can_be_retried(client, tenant, db, drain_jobs):
    created = (await client.post(f"{API}/sources", json={"title": "Recoverable", "text": "reschedule"})).json()[0]
    source_id = UUID(created["id"])
    await db.execute(
        """
        UPDATE jobs j SET status = 'failed', attempts = max_attempts, finished_at = now()
        FROM kb_sources s WHERE j.tenant_id = $1 AND s.tenant_id = $1 AND j.id = s.ingest_job_id AND s.id = $2
        """,
        tenant,
        source_id,
    )
    assert await run_recurring("kb.reconcile_ingest", force=True)
    url = f"{API}/sources/{source_id}"
    assert (await client.get(url)).json()["status"] == "failed"
    assert (await client.post(f"{url}/retry")).json()["status"] == "pending"
    await drain_jobs()
    assert (await client.get(url)).json()["status"] == "ready"


@pytest.mark.parametrize("failed", [False, True], ids=["ready", "failed"])
@pytest.mark.parametrize("approve_first", [False, True], ids=["queued-before-approval", "queued-after-approval"])
async def test_retry_keeps_approved_edit(
    client, drain_jobs, db, tenant, other_tenant, make_link, make_token, failed, approve_first
):
    created = await client.post(f"{API}/sources", json={"title": "Shipping", "text": "Ship on Tuesday."})
    source_id = created.json()[0]["id"]
    url = f"{API}/sources/{source_id}"
    await drain_jobs()
    page_url = f"{API}/pages/{(await client.get(url)).json()['page_id']}"
    page = (await client.get(page_url)).json()

    link = await make_link(label="Aster", scopes=["kb:read", "kb:write"])
    _, token, _ = await make_token(link)
    proposed = await client.post(
        f"/mcp/l/{link['public_id']}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "kb_propose_edit",
                "arguments": {
                    "page": page["id"],
                    "base_hash": page["content_hash"],
                    "body_md": "Ship on Friday.",
                    "summary": "Reschedule",
                },
            },
        },
    )
    proposal_id = proposed.json()["result"]["structuredContent"]["id"]

    if failed:
        # A later import of a source that already has a page ran out of attempts.
        assert (await client.post(f"{url}/retry")).json()["status"] == "pending"
        await db.execute(
            """
            UPDATE jobs j SET status = 'failed', attempts = max_attempts, finished_at = now()
            FROM kb_sources s WHERE j.tenant_id = $1 AND s.tenant_id = $1 AND j.id = s.ingest_job_id AND s.id = $2
            """,
            tenant,
            UUID(source_id),
        )
        assert await run_recurring("kb.reconcile_ingest", force=True)
        assert (await client.get(url)).json()["status"] == "failed"

    async def approve():
        assert (await client.post(f"{API}/proposals/{proposal_id}/accept")).status_code == 200

    if approve_first:
        await approve()
    assert (await client.post(f"{url}/retry")).json()["status"] == "pending"
    if not approve_first:
        await approve()
    approved = (await client.get(page_url)).json()
    records = (await client.get(f"{page_url}/records")).json()

    # The other workspace can neither retry this source nor touch its queued job.
    with pytest.raises(NotFound):
        await sources.retry(other_tenant, UUID(source_id))

    await drain_jobs()
    assert (await client.get(page_url)).json() == approved
    assert approved["body_md"] == "Ship on Friday."
    latest = (await client.get(f"{API}/log?limit=1")).json()[0]
    assert latest["action"] == "source.ingested" and "Kept the reviewed page" in latest["note"]
    assert (await client.get(f"{page_url}/records")).json() == records
    source = (await client.get(url)).json()
    assert (source["status"], source["error"]) == ("ready", None)
    foreign_pages = "SELECT count(*) FROM kb_pages WHERE tenant_id = $1 AND kind <> 'index'"
    assert await db.fetchval(foreign_pages, other_tenant) == 0


async def test_retry_preserves_direct_owner_edit(client, drain_jobs):
    source = (await client.post(f"{API}/sources", json={"title": "Pickup", "text": "Dock two."})).json()[0]
    await drain_jobs()
    url = f"{API}/sources/{source['id']}"
    page_url = f"{API}/pages/{(await client.get(url)).json()['page_id']}"
    original = (await client.get(page_url)).json()
    assert (await client.post(f"{url}/retry")).json()["status"] == "pending"
    edited = await client.put(page_url, json={"expected_hash": original["content_hash"], "body_md": "Dock five."})
    assert edited.status_code == 200
    await drain_jobs()
    assert (await client.get(page_url)).json() == edited.json()
    assert (await client.get(url)).json()["status"] == "ready"
