import asyncio
import re
from io import BytesIO
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile

from demarly import db
from demarly.config import get_settings
from demarly.errors import Conflict
from demarly.storage import safe_filename

from . import journal, pages
from .retrieval import search_with_mode
from .schemas import PageCreate, PageUpdate, RecordHit

_INDEX_TARGET = re.compile(r"\]\(/knowledge/([0-9a-f-]{36})\)")


async def search(tenant_id: UUID, query: str, *, limit: int = 8) -> list[RecordHit]:
    """SPEC retrieval entry point for Desk and handoff context."""
    hits, _ = await search_with_mode(tenant_id, query, limit=limit)
    return hits


async def create_page(tenant_id: UUID, author_id: UUID, values: PageCreate) -> dict:
    async with db.transaction():
        await pages.lock_tree(tenant_id)
        row = await pages.save(
            tenant_id,
            {"title": values.title, "parent_id": values.parent_id, "body": values.body_md},
            actor_type="user",
            actor_id=author_id,
        )
        await journal.append(tenant_id, "page.created", actor_type="user", actor_id=author_id, page_id=row["id"])
        return await pages.get(tenant_id, row["id"])


async def update_page(tenant_id: UUID, author_id: UUID, page_id: UUID, values: PageUpdate) -> dict:
    patch = values.model_dump(exclude_unset=True, exclude={"expected_hash"})
    if "body_md" in patch:
        patch["body"] = patch.pop("body_md")
    async with db.transaction():
        await pages.lock_tree(tenant_id)
        current = await pages.get_row(tenant_id, page_id)
        if values.expected_hash != current["content_hash"]:
            raise Conflict(
                "The page has changed.",
                code="hash_mismatch",
                details={"current_hash": current["content_hash"]},
            )
        if patch:
            await pages.save(tenant_id, patch, current=current, actor_type="user", actor_id=author_id)
            await journal.append(tenant_id, "page.updated", actor_type="user", actor_id=author_id, page_id=page_id)
        return await pages.get(tenant_id, page_id)


async def delete_page(tenant_id: UUID, author_id: UUID, page_id: UUID) -> None:
    async with db.transaction():
        await pages.lock_tree(tenant_id)
        await pages.get_row(tenant_id, page_id)
        await journal.append(tenant_id, "page.deleted", actor_type="user", actor_id=author_id, page_id=page_id)
        await pages.remove(tenant_id, page_id)


async def stats(tenant_id: UUID) -> dict:
    await pages.ensure_index(tenant_id)
    counts = await db.fetchrow(
        """
        SELECT (SELECT count(*) FROM kb_pages WHERE tenant_id = $1) AS pages,
               (SELECT count(*) FROM kb_records WHERE tenant_id = $1) AS records,
               (SELECT count(*) FROM kb_sources WHERE tenant_id = $1) AS sources
        """,
        tenant_id,
    )
    return {**counts, "embeddings_enabled": get_settings().embeddings_configured}


def _zip_pages(rows: list[dict]) -> bytes:
    output = BytesIO()
    names = {
        str(row["id"]): f"{row['slug']}.md" if safe_filename(row["slug"]) == row["slug"] else f"{row['id']}.md"
        for row in rows
    }
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for row in rows:
            body = row["body"]
            if row["kind"] == "index":
                body = _INDEX_TARGET.sub(lambda m: f"]({names[m[1]]})" if m[1] in names else m[0], body)
            archive.writestr(names[str(row["id"])], body)
    return output.getvalue()


async def export(tenant_id: UUID) -> bytes:
    await pages.ensure_index(tenant_id)
    rows = await db.fetch("SELECT id, slug, body, kind FROM kb_pages WHERE tenant_id = $1 ORDER BY slug", tenant_id)
    return await asyncio.to_thread(_zip_pages, rows)
