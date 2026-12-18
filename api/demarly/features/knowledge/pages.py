import json
import re
from collections import defaultdict
from unicodedata import normalize
from uuid import UUID

from demarly import db
from demarly.config import get_settings
from demarly.errors import BadRequest, Conflict, NotFound
from demarly.events import publish
from demarly.ids import new_public_id, next_number
from demarly.jobs import enqueue
from demarly.storage import safe_filename

from .markdown import Chunk, digest, prepare

_SUMMARY = """
    p.id, p.parent_id, p.slug, p.title, p.kind, p.position, p.updated_at,
    jsonb_build_object('type', p.author_type, 'label',
        COALESCE(u.name, l.label, a.name, initcap(p.author_type))) AS updated_by,
    (SELECT count(*) FROM kb_records r WHERE r.tenant_id = p.tenant_id AND r.page_id = p.id) AS record_count
"""
_PAGE_TABLE = """
    FROM kb_pages p
    LEFT JOIN users u ON p.author_type = 'user' AND u.id = p.author_id
    LEFT JOIN agent_links l ON p.author_type = 'link' AND l.tenant_id = p.tenant_id AND l.id = p.author_id
    LEFT JOIN agents a ON p.author_type = 'agent' AND a.tenant_id = p.tenant_id AND a.id = p.author_id
"""
RECORD_FIELDS = """
    r.id, r.citation_id, r.page_id, p.title AS page_title, NULLIF(r.heading, '') AS heading, r.text, r.ordinal
"""


async def lock_tree(tenant_id: UUID) -> None:
    # Serialize topology mutations, slug allocation and index regeneration for this tenant.
    await db.fetchval("SELECT id FROM tenants WHERE id = $1 FOR NO KEY UPDATE", tenant_id)


async def get_row(tenant_id: UUID, page_id: UUID) -> dict:
    row = await db.fetchrow("SELECT * FROM kb_pages WHERE tenant_id = $1 AND id = $2", tenant_id, page_id)
    if row is None:
        raise NotFound("Page not found.")
    return row


async def resolve(tenant_id: UUID, *, page: str | None = None, citation: str | None = None) -> UUID:
    if (page is None) == (citation is None):
        raise BadRequest("Supply a page id, slug, or citation id.")
    if "\0" in (page or citation):
        raise BadRequest("Invalid page or citation id.")
    if citation is not None:
        page_id = await db.fetchval(
            "SELECT page_id FROM kb_records WHERE tenant_id = $1 AND citation_id = $2",
            tenant_id,
            citation.upper(),
        )
    else:
        try:
            page_uuid = UUID(page)
        except ValueError:
            page_uuid = None
        page_id = await db.fetchval(
            """
            SELECT id FROM kb_pages WHERE tenant_id = $1 AND (id = $2 OR slug = $3)
            ORDER BY (id = $2) DESC NULLS LAST LIMIT 1
            """,
            tenant_id,
            page_uuid,
            page.lower(),
        )
    if page_id is None:
        raise NotFound("Page or citation not found.")
    return page_id


async def tree(tenant_id: UUID) -> list[dict]:
    await ensure_index(tenant_id)
    return await db.fetch(
        f"""SELECT {_SUMMARY} {_PAGE_TABLE} WHERE p.tenant_id = $1
        ORDER BY p.parent_id NULLS FIRST, p.position, lower(p.title), p.id""",
        tenant_id,
    )


async def _summary(tenant_id: UUID, page_id: UUID) -> dict:
    return await db.fetchrow(
        f"SELECT {_SUMMARY} {_PAGE_TABLE} WHERE p.tenant_id = $1 AND p.id = $2", tenant_id, page_id
    )


async def get(tenant_id: UUID, page_id: UUID) -> dict:
    row = await db.fetchrow(
        f"""SELECT {_SUMMARY}, p.body AS body_md, p.content_hash, p.source_id
        {_PAGE_TABLE} WHERE p.tenant_id = $1 AND p.id = $2""",
        tenant_id,
        page_id,
    )
    if row is None:
        raise NotFound("Page not found.")
    row["backlinks"] = await db.fetch(
        """
        WITH target AS (
            SELECT id, slug, lower(regexp_replace(btrim(title), '[[:space:]]+', ' ', 'g')) AS title
            FROM kb_pages WHERE tenant_id = $1 AND id = $2
        ),
        title_target AS (
            SELECT p.id FROM kb_pages p CROSS JOIN target t
            WHERE p.tenant_id = $1 AND (p.slug = t.title OR
                lower(regexp_replace(btrim(p.title), '[[:space:]]+', ' ', 'g')) = t.title)
            ORDER BY (p.slug = t.title) DESC, p.parent_id NULLS FIRST, p.position, lower(p.title), p.id LIMIT 1
        )
        SELECT p.id, p.title FROM kb_pages p CROSS JOIN target t
        WHERE p.tenant_id = $1 AND p.id <> t.id AND (
            p.wiki_targets && ARRAY[t.id::text, t.slug] OR
            (t.id = (SELECT id FROM title_target) AND p.wiki_targets @> ARRAY[t.title])
        )
        ORDER BY lower(p.title), p.id
        """,
        tenant_id,
        page_id,
    )
    return row


async def records(tenant_id: UUID, page_id: UUID, *, limit: int | None = None, offset: int = 0) -> list[dict]:
    await get_row(tenant_id, page_id)
    return await db.fetch(
        f"""
        SELECT {RECORD_FIELDS} FROM kb_records r JOIN kb_pages p ON (p.tenant_id, p.id) = (r.tenant_id, r.page_id)
        WHERE r.tenant_id = $1 AND r.page_id = $2 ORDER BY r.ordinal LIMIT $3 OFFSET $4
        """,
        tenant_id,
        page_id,
        limit,
        offset,
    )


async def _slug(tenant_id: UUID, title: str, page_id: UUID | None = None) -> str:
    ascii_title = normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    stem = re.sub(r"[^a-z0-9]+", "-", ascii_title).strip("-")[:100].rstrip("-") or "page"
    stem = safe_filename(stem, default="page")
    existing = await db.fetch(
        """
        SELECT slug FROM kb_pages WHERE tenant_id = $1 AND id IS DISTINCT FROM $2
        AND (slug = $3 OR slug LIKE $3 || '-%')
        """,
        tenant_id,
        page_id,
        stem,
    )
    taken = {r["slug"] for r in existing} | {"index"}
    slug = stem
    suffix = 2
    while slug in taken:
        slug = f"{stem}-{suffix}"
        suffix += 1
    return slug


async def _validate_parent(tenant_id: UUID, parent_id: UUID | None, page_id: UUID | None) -> None:
    if parent_id is None:
        return
    parent = await get_row(tenant_id, parent_id)
    if parent["kind"] == "index":
        raise BadRequest("The generated index cannot be a parent.")
    if page_id is not None and await db.fetchval(
        """
        WITH RECURSIVE ancestors AS (
            SELECT id, parent_id FROM kb_pages WHERE tenant_id = $1 AND id = $2
            UNION
            SELECT p.id, p.parent_id FROM kb_pages p JOIN ancestors a ON p.id = a.parent_id
            WHERE p.tenant_id = $1
        )
        SELECT EXISTS (SELECT 1 FROM ancestors WHERE id = $3)
        """,
        tenant_id,
        parent_id,
        page_id,
    ):
        raise BadRequest("A page cannot move below itself.")


def _content_hash(row: dict, version: int) -> str:
    return digest(json.dumps([row[k] for k in ("title", "body", "parent_id", "position")] + [version], default=str))


async def _replace_records(
    tenant_id: UUID,
    row: dict,
    chunks: list[Chunk],
    source_number: int | None,
    embeddings: list[list[float]] | None,
    model: str | None,
) -> None:
    prefix = f"SRC-{source_number:02d}" if source_number is not None else f"PG-{row['number']:02d}"
    entries = [
        (
            tenant_id,
            row["id"],
            row["source_id"],
            f"{prefix}-P{ordinal:02d}",
            ordinal,
            chunk.heading,
            chunk.text,
            digest(chunk.heading + "\0" + chunk.text),
            chunk.start_line,
            chunk.end_line,
            embeddings[ordinal - 1] if embeddings is not None else None,
            model,
        )
        for ordinal, chunk in enumerate(chunks, 1)
    ]
    await db.execute(
        """
        DELETE FROM kb_records WHERE tenant_id = $1 AND page_id = $2
        AND NOT (citation_id = ANY($3::text[]))
        """,
        tenant_id,
        row["id"],
        [entry[3] for entry in entries],
    )
    await db.executemany(
        """
        INSERT INTO kb_records (
            tenant_id, page_id, source_id, citation_id, ordinal, heading, text, content_hash,
            start_line, end_line, embedding, embedding_model
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
        ON CONFLICT (tenant_id, citation_id) DO UPDATE SET
            ordinal = EXCLUDED.ordinal, heading = EXCLUDED.heading, text = EXCLUDED.text,
            content_hash = EXCLUDED.content_hash, start_line = EXCLUDED.start_line, end_line = EXCLUDED.end_line,
            embedding = CASE WHEN EXCLUDED.embedding IS NULL AND kb_records.content_hash = EXCLUDED.content_hash
                             THEN kb_records.embedding ELSE EXCLUDED.embedding END,
            embedding_model = CASE WHEN EXCLUDED.embedding IS NULL AND kb_records.content_hash = EXCLUDED.content_hash
                                   THEN kb_records.embedding_model ELSE EXCLUDED.embedding_model END
        """,
        entries,
    )


async def save(
    tenant_id: UUID,
    patch: dict,
    *,
    actor_type: str,
    actor_id: UUID | None,
    current: dict | None = None,
    source: dict | None = None,
    prepared: tuple[list[Chunk], list[str]] | None = None,
    embeddings: list[list[float]] | None = None,
    model: str | None = None,
) -> dict:
    """Persist a revision inside the caller's transaction and tenant tree lock."""
    if current and current["kind"] == "index":
        raise Conflict("The generated index is read-only.", code="generated_page")
    row = {
        "body": "",
        "parent_id": None,
        **(current or {}),
        **patch,
    }
    await _validate_parent(tenant_id, row["parent_id"], row.get("id"))
    if "position" not in patch and (current is None or row["parent_id"] != current["parent_id"]):
        row["position"] = await db.fetchval(
            """
            SELECT LEAST(COALESCE(max(position)::bigint + 1, 0), 2147483647)::int FROM kb_pages
            WHERE tenant_id = $1 AND parent_id IS NOT DISTINCT FROM $2 AND kind <> 'index'
            """,
            tenant_id,
            row["parent_id"],
        )
    if current is None or row["title"] != current["title"]:
        row["slug"] = await _slug(tenant_id, row["title"], row.get("id"))
    row["source_id"] = source["id"] if source else row.get("source_id")
    if row["source_id"] and source is None:
        source = await db.fetchrow(
            "SELECT number FROM kb_sources WHERE tenant_id = $1 AND id = $2",
            tenant_id,
            row["source_id"],
        )
    if source is None and row.get("number") is None:
        row["number"] = await next_number(tenant_id, "kb.page")
    chunks, targets = prepared if prepared is not None else prepare(row["body"])
    version = (current["version"] + 1) if current else 1
    args = (
        tenant_id,
        row["parent_id"],
        row["slug"],
        row["title"],
        row["body"],
        _content_hash(row, version),
        row["position"],
        version,
        actor_type,
        actor_id,
        targets,
        row.get("number"),
    )
    if current is None:
        saved = await db.fetchrow(
            """
            INSERT INTO kb_pages (
                tenant_id, parent_id, slug, title, body, content_hash, position, version, author_type,
                author_id, wiki_targets, number, source_id, kind, public_id
            ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15) RETURNING *
            """,
            *args,
            row["source_id"],
            "source" if source else "page",
            new_public_id("pg"),
        )
    else:
        saved = await db.fetchrow(
            """
            UPDATE kb_pages SET parent_id=$2, slug=$3, title=$4, body=$5, content_hash=$6, position=$7,
                version=$8, author_type=$9, author_id=$10, wiki_targets=$11, number=$12
            WHERE tenant_id=$1 AND id=$13 RETURNING *
            """,
            *args,
            current["id"],
        )
    await _replace_records(tenant_id, saved, chunks, source["number"] if source else None, embeddings, model)
    if chunks and embeddings is None and get_settings().embeddings_configured:
        await enqueue(
            "kb.ingest",
            {"page_id": str(saved["id"]), "content_hash": saved["content_hash"]},
            tenant_id=tenant_id,
            dedupe_key=f"page:{saved['id']}:{version}",
        )
    await refresh_index(tenant_id)
    await emit(tenant_id, await _summary(tenant_id, saved["id"]))
    return saved


async def emit(tenant_id: UUID, summary: dict) -> None:
    await publish(tenant_id, "tenant", {"page": summary}, event="kb.page")


async def remove(tenant_id: UUID, page_id: UUID) -> None:
    summary = await _summary(tenant_id, page_id)
    if summary is None:
        raise NotFound("Page not found.")
    if summary["kind"] == "index":
        raise Conflict("The generated index is read-only.", code="generated_page")
    # The parent FK promotes children to the root. Update their hashes and emit their new positions.
    children = await db.fetch("SELECT * FROM kb_pages WHERE tenant_id = $1 AND parent_id = $2", tenant_id, page_id)
    for child in children:
        child["parent_id"] = None
        version = child["version"] + 1
        await db.execute(
            "UPDATE kb_pages SET parent_id = NULL, version = $3, content_hash = $4 WHERE tenant_id = $1 AND id = $2",
            tenant_id,
            child["id"],
            version,
            _content_hash(child, version),
        )
        await emit(tenant_id, await _summary(tenant_id, child["id"]))
    await db.execute("DELETE FROM kb_pages WHERE tenant_id = $1 AND id = $2", tenant_id, page_id)
    await refresh_index(tenant_id)
    await emit(tenant_id, summary)


def _markdown_label(title: str) -> str:
    return re.sub(r"([^\w\s])", r"\\\1", title)


async def ensure_index(tenant_id: UUID) -> None:
    if await db.fetchval("SELECT id FROM kb_pages WHERE tenant_id = $1 AND kind = 'index'", tenant_id) is None:
        async with db.transaction():
            await lock_tree(tenant_id)
            await refresh_index(tenant_id)


async def refresh_index(tenant_id: UUID) -> None:
    rows = await db.fetch(
        """
        SELECT id, parent_id, slug, title FROM kb_pages WHERE tenant_id = $1 AND kind <> 'index'
        ORDER BY position, lower(title), id
        """,
        tenant_id,
    )
    children = defaultdict(list)
    for row in rows:
        children[row["parent_id"]].append(row)
    lines = ["# Index", ""]
    stack = [(row, 0) for row in reversed(children[None])]
    while stack:
        row, depth = stack.pop()
        lines.append(f"{'  ' * depth}- [{_markdown_label(row['title'])}](/knowledge/{row['id']})")
        stack.extend((child, depth + 1) for child in reversed(children[row["id"]]))
    body = "\n".join(lines) + "\n"
    changed = await db.fetchval(
        """
        INSERT INTO kb_pages (tenant_id, public_id, slug, title, body, content_hash, kind, author_type, position)
        VALUES ($1, $2, 'index', 'Index', $3, $4, 'index', 'system', -1)
        ON CONFLICT (tenant_id) WHERE kind = 'index' DO UPDATE SET
            body = EXCLUDED.body, content_hash = EXCLUDED.content_hash, version = kb_pages.version + 1
        WHERE kb_pages.body IS DISTINCT FROM EXCLUDED.body RETURNING id
        """,
        tenant_id,
        new_public_id("pg"),
        body,
        digest(body),
    )
    if changed:
        await emit(tenant_id, await _summary(tenant_id, changed))
