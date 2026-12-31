import re
from uuid import UUID

from asyncpg import InvalidRegularExpressionError, QueryCanceledError

from demarly import db
from demarly.core.links import LinkContext
from demarly.errors import BadRequest, Forbidden, NotFound

from . import pages
from .retrieval import search_with_mode

_LIST_LIMIT = 100
_MARKDOWN_LIMIT = 8000
_RECORD_LIMIT = 8
_CITATION = re.compile(r"(?:SRC|PG)-[0-9]+-P[0-9]+", re.IGNORECASE)


async def get_grant(link: LinkContext) -> db.Row | None:
    return await db.fetchrow(
        """
        SELECT mode, tools FROM link_grants
        WHERE tenant_id = $1 AND link_id = $2 AND resource_type = 'knowledge' AND resource_key = 'all'
        """,
        link.tenant_id,
        link.link_id,
    )


def grant_allows(grant: db.Row | None, tool: str, *, write: bool) -> bool:
    if grant is None:
        return True
    mode = grant["mode"]
    if mode == "custom":
        return tool in grant["tools"]
    return mode in {"propose", "read_write"} or (mode == "read" and not write)


async def check_access(link: LinkContext, tool: str, *, write: bool = False) -> None:
    link.require_scope("kb:write" if write else "kb:read")
    if not grant_allows(await get_grant(link), tool, write=write):
        raise Forbidden("This link's knowledge grant does not allow that operation.")


async def search(tenant_id: UUID, query: str, limit: int) -> dict:
    hits, mode = await search_with_mode(tenant_id, query, limit=limit)
    return {"hits": [hit.model_dump(mode="json") for hit in hits], "mode": mode}


async def list_pages(tenant_id: UUID, parent: str | None = None, offset: int = 0) -> dict:
    await pages.ensure_index(tenant_id)
    parent_id = await pages.resolve(tenant_id, page=parent) if parent else None
    rows = await db.fetch(
        """
        SELECT p.id, p.parent_id, p.slug, p.title, p.kind, (
            SELECT citation_id FROM kb_records r WHERE r.tenant_id = p.tenant_id AND r.page_id = p.id
            ORDER BY r.ordinal LIMIT 1
        ) AS citation_id
        FROM kb_pages p WHERE p.tenant_id = $1 AND ($2::uuid IS NULL OR p.parent_id = $2)
        ORDER BY p.parent_id NULLS FIRST, p.position, lower(p.title), p.id LIMIT $3 OFFSET $4
        """,
        tenant_id,
        parent_id,
        _LIST_LIMIT + 1,
        offset,
    )
    return {"pages": rows[:_LIST_LIMIT], "next_offset": offset + _LIST_LIMIT if len(rows) > _LIST_LIMIT else None}


async def read(
    tenant_id: UUID,
    *,
    page: str | None,
    citation: str | None,
    offset: int = 0,
    record_offset: int | None = None,
) -> dict:
    await pages.ensure_index(tenant_id)
    async with db.transaction(isolation="repeatable_read"):
        try:
            page_id = await pages.resolve(tenant_id, page=page, citation=citation)
        except NotFound:
            if citation is not None or page is None or not _CITATION.fullmatch(page):
                raise
            citation = page
            page_id = await pages.resolve(tenant_id, citation=citation)
        row = await pages.get(tenant_id, page_id)
        if citation and record_offset is None:
            ordinal = await db.fetchval(
                "SELECT ordinal FROM kb_records WHERE tenant_id = $1 AND page_id = $2 AND citation_id = $3",
                tenant_id,
                page_id,
                citation.upper(),
            )
            record_offset = ordinal - 1
        record_offset = record_offset or 0
        records = await pages.records(tenant_id, page_id, limit=_RECORD_LIMIT + 1, offset=record_offset)
    markdown = row["body_md"]
    row["body_md"] = markdown[offset : offset + _MARKDOWN_LIMIT]
    row["backlinks"] = row["backlinks"][:20]
    return {
        "page": row,
        "records": records[:_RECORD_LIMIT],
        "next_offset": offset + _MARKDOWN_LIMIT if len(markdown) > offset + _MARKDOWN_LIMIT else None,
        "next_record_offset": record_offset + _RECORD_LIMIT if len(records) > _RECORD_LIMIT else None,
    }


async def grep(
    tenant_id: UUID,
    pattern: str,
    *,
    regex: bool,
    context: int,
    limit: int,
    page: str | None = None,
) -> dict:
    page_id = await pages.resolve(tenant_id, page=page) if page else None
    try:
        async with db.transaction():
            await db.execute("SET LOCAL statement_timeout = '1500ms'")
            matches = await db.fetch(
                """
                SELECT p.id AS page_id, p.title AS page_title, n.line_number, left(n.line, 450) AS text,
                    ARRAY(SELECT left(s, 180) FROM unnest(
                        lines.body[greatest(1, n.line_number::int - $4) : n.line_number::int - 1]) AS s) AS before,
                    ARRAY(SELECT left(s, 180) FROM unnest(
                        lines.body[n.line_number::int + 1 : n.line_number::int + $4]) AS s) AS after,
                    ARRAY(SELECT r.citation_id FROM kb_records r WHERE r.tenant_id = p.tenant_id
                        AND r.page_id = p.id AND n.line_number BETWEEN r.start_line AND r.end_line
                        ORDER BY r.ordinal LIMIT 5) AS citation_ids
                FROM kb_pages p
                CROSS JOIN LATERAL (SELECT string_to_array(p.body, chr(10)) AS body) AS lines
                CROSS JOIN LATERAL unnest(lines.body) WITH ORDINALITY AS n(line, line_number)
                WHERE p.tenant_id = $1 AND ($5::uuid IS NULL OR p.id = $5) AND
                    CASE WHEN $3 THEN n.line ~* $2 ELSE strpos(lower(n.line), lower($2)) > 0 END
                ORDER BY p.id, n.line_number LIMIT $6
                """,
                tenant_id,
                pattern,
                regex,
                context,
                page_id,
                limit + 1,
            )
    except InvalidRegularExpressionError as exc:
        raise BadRequest("Invalid regular expression.", code="invalid_regex") from exc
    except QueryCanceledError as exc:
        raise BadRequest("Search took too long. Use a simpler pattern or specify a page.", code="grep_timeout") from exc
    return {"matches": matches[:limit], "truncated": len(matches) > limit}
