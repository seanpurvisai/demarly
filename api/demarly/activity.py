"""Audit and activity feed.

    await log_activity(tenant_id, actor_type="user", actor_id=principal.user_id,
                       action="link.created", entity_type="link", entity_id=link["id"],
                       details={"label": link["label"]})

Each row gets a global, increasing `seq` used as the paging cursor. The row is also published on
the `tenant` topic as event `activity`, so open cockpits update live. Never put secrets or raw tool
arguments in `details`.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from demarly import db
from demarly.events import TOPIC_TENANT, publish_rows

ACTOR_TYPES = ("user", "link", "agent", "orchestrator", "system")
MAX_PAGE = 200


async def log_activity(
    tenant_id: UUID,
    *,
    actor_type: str,
    action: str,
    actor_id: UUID | None = None,
    entity_type: str | None = None,
    entity_id: UUID | str | None = None,
    details: dict[str, Any] | None = None,
    notify: bool = True,
) -> dict[str, Any]:
    """Append one activity row and return it. Joins the caller's transaction when there is one."""
    rows = await log_activities(
        tenant_id, [entity_id], actor_type=actor_type, actor_id=actor_id, action=action,
        entity_type=entity_type, details=details, notify=notify,
    )
    return rows[0]


async def log_activities(
    tenant_id: UUID,
    entity_ids: Sequence[UUID | str | None],
    *,
    actor_type: str,
    action: str,
    actor_id: UUID | None = None,
    entity_type: str | None = None,
    details: dict[str, Any] | None = None,
    notify: bool = True,
) -> list[dict[str, Any]]:
    """Record the same action on several entities, retaining one row and event per entity."""
    if actor_type not in ACTOR_TYPES:
        raise ValueError(f"unknown actor_type {actor_type!r}; expected one of {ACTOR_TYPES}")
    if not entity_ids:
        return []
    rows = await db.fetch(
        """
        INSERT INTO activity_log (tenant_id, actor_type, actor_id, action, entity_type, entity_id, details)
        SELECT $1, $2, $3, $4, $5, id, $7 FROM unnest($6::text[]) WITH ORDINALITY AS e(id, ord) ORDER BY ord
        RETURNING id, tenant_id, seq, actor_type, actor_id, action, entity_type, entity_id, details, created_at
        """,
        tenant_id,
        actor_type,
        actor_id,
        action,
        entity_type,
        [str(value) if value is not None else None for value in entity_ids],
        details or {},
    )
    rows.sort(key=lambda row: row["seq"])
    if notify:
        await publish_rows(tenant_id, TOPIC_TENANT, rows, event="activity")
    return rows


async def list_activity(
    tenant_id: UUID,
    *,
    after: int | None = None,
    before: int | None = None,
    limit: int = 50,
    entity_type: str | None = None,
    entity_id: UUID | str | None = None,
    action_prefix: str | None = None,
) -> list[dict[str, Any]]:
    """One page of the feed.

    With `after`: rows newer than that seq, oldest first (catching up). Otherwise newest first,
    optionally older than `before` (scrolling back).
    """
    limit = max(1, min(int(limit), MAX_PAGE))
    ascending = after is not None
    return await db.fetch(
        f"""
        SELECT id, tenant_id, seq, actor_type, actor_id, action, entity_type, entity_id, details, created_at
        FROM activity_log
        WHERE tenant_id = $1
          AND ($2::bigint IS NULL OR seq > $2)
          AND ($3::bigint IS NULL OR seq < $3)
          AND ($4::text IS NULL OR entity_type = $4)
          AND ($5::text IS NULL OR entity_id = $5)
          AND ($6::text IS NULL OR starts_with(action, $6))
        ORDER BY seq {"ASC" if ascending else "DESC"}
        LIMIT $7
        """,
        tenant_id,
        after,
        before,
        entity_type,
        str(entity_id) if entity_id is not None else None,
        action_prefix,
        limit,
    )
