from uuid import UUID

from demarly import db

_FIELDS = """
    id, action, page_id, details->>'page_title' AS page_title,
    jsonb_build_object('type', actor_type, 'label', details->>'actor_label') AS actor,
    NULLIF(summary, '') AS note, created_at
"""


async def append(
    tenant_id: UUID,
    action: str,
    *,
    actor_type: str,
    actor_id: UUID | None = None,
    page_id: UUID | None = None,
    proposal_id: UUID | None = None,
    source_id: UUID | None = None,
    note: str = "",
) -> dict:
    return await db.fetchrow(
        f"""
        INSERT INTO kb_log (tenant_id, action, page_id, source_id, proposal_id, actor_type, actor_id, summary, details)
        SELECT $1, $2, $3, $4, $5, $6, $7, $8, jsonb_build_object(
            'page_title', (SELECT title FROM kb_pages WHERE tenant_id = $1 AND id = $3),
            'actor_label', CASE
                WHEN $6 = 'user' THEN COALESCE(
                    (SELECT u.name FROM tenants t JOIN users u ON u.id = t.owner_user_id
                     WHERE t.id = $1 AND u.id = $7), 'User')
                WHEN $6 = 'link' THEN COALESCE(
                    (SELECT label FROM agent_links WHERE tenant_id = $1 AND id = $7), 'Link')
                ELSE initcap($6)
            END
        ) RETURNING {_FIELDS}
        """,
        tenant_id,
        action,
        page_id,
        source_id,
        proposal_id,
        actor_type,
        actor_id,
        note,
    )


async def list_entries(tenant_id: UUID, limit: int) -> list[dict]:
    return await db.fetch(
        f"SELECT {_FIELDS} FROM kb_log WHERE tenant_id = $1 ORDER BY seq DESC LIMIT $2",
        tenant_id,
        limit,
    )
