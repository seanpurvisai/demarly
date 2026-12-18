"""One ordered list of everything waiting on the user.

The ordering follows Orca's `src/shared/bots/needs-you-fold.ts` (MIT, (c) 2026 Lovecast Inc.): the
idea was ported, no code was copied. Approvals come first and are never folded away; the list
shows `max(cap, number of approvals)` rows and the rest sit behind a footer. Demarly adds two more
groups after the approvals: questions from agents, then handoffs that failed or expired and that
the user has not dismissed. Within a group, the newest comes first.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from demarly import db
from demarly.core import services

from . import service

logger = logging.getLogger("demarly.handoffs.needs_you")

APPROVALS_PENDING = "demarly.features.connectors.approvals.list_pending"
NEEDS_YOU_CAP = 5
GROUP_ORDER = {"approval": 0, "question": 1, "failure": 2}
_EPOCH = datetime.fromtimestamp(0, UTC)


def fold(rows: list[dict[str, Any]], *, cap: int = NEEDS_YOU_CAP) -> dict[str, Any]:
    """Order the rows and say how many to show before the footer.

    `rows` need `kind` (approval | question | failure) and `created_at`. Approvals are never hidden,
    so the visible count is `max(cap, approvals)`, clamped to the number of rows.
    """

    def stamp(row: dict[str, Any]) -> float:
        value = row.get("created_at")
        if isinstance(value, str):
            try:
                value = datetime.fromisoformat(value)
            except ValueError:
                value = None
        if not isinstance(value, datetime):
            value = _EPOCH
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.timestamp()

    ordered = sorted(rows, key=lambda row: (GROUP_ORDER.get(row["kind"], len(GROUP_ORDER)), -stamp(row)))
    approvals = sum(1 for row in ordered if row["kind"] == "approval")
    visible = min(len(ordered), max(cap, approvals))
    return {"ordered": ordered, "visible": visible, "hidden": len(ordered) - visible}


def _plain(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    if hasattr(value, "model_dump"):
        return value.model_dump()
    return dict(vars(value))


async def _pending_approvals(tenant_id: UUID) -> list[dict[str, Any]]:
    if not services.available(APPROVALS_PENDING):
        return []
    try:
        return [_plain(a) for a in await services.call(APPROVALS_PENDING, tenant_id)]
    except Exception:
        logger.exception("could not list pending approvals")
        return []


async def needs_you(tenant_id: UUID) -> dict[str, Any]:
    """`{items, counts, visible, hidden}`; see docs/build/API-orchestration.md, `NeedsYou`."""
    approvals = await _pending_approvals(tenant_id)
    questions = await db.fetch(
        "SELECT * FROM handoffs WHERE tenant_id = $1 AND state = 'needs_input' ORDER BY question_at DESC LIMIT 200",
        tenant_id,
    )
    failures = await db.fetch(
        """
        SELECT * FROM handoffs
        WHERE tenant_id = $1 AND state IN ('failed', 'expired') AND acknowledged_at IS NULL
        ORDER BY finished_at DESC
        LIMIT 200
        """,
        tenant_id,
    )

    # Approvals raised during a handoff link back to its thread and agent.
    related_ids = []
    for approval in approvals:
        try:
            if approval.get("handoff_id"):
                related_ids.append(UUID(str(approval["handoff_id"])))
        except ValueError:
            continue
    related = await service.get_many(tenant_id, related_ids)

    rows: list[dict[str, Any]] = []
    for approval in approvals:
        handoff = related.get(UUID(str(approval["handoff_id"]))) if approval.get("handoff_id") else None
        rows.append(
            {
                "key": f"approval:{approval.get('id')}",
                "kind": "approval",
                "title": str(approval.get("title") or "Approval needed"),
                "detail": str(approval.get("summary") or ""),
                "created_at": approval.get("created_at"),
                "handoff_id": approval.get("handoff_id"),
                "thread_id": handoff["thread_id"] if handoff else None,
                "agent_id": approval.get("agent_id") or (handoff["agent_id"] if handoff else None),
                "agent_name": handoff["agent_name"] if handoff else approval.get("link_label"),
                "approval": approval,
                "handoff": handoff,
            }
        )
    for row in questions:
        public = service.to_public(row)
        rows.append(
            {
                "key": f"question:{row['id']}",
                "kind": "question",
                "title": f"{public['agent_name'] or 'An agent'} asks about {public['display_id']}",
                "detail": row["question"] or "",
                "created_at": row["question_at"] or row["updated_at"],
                "handoff_id": row["id"],
                "thread_id": row["thread_id"],
                "agent_id": row["agent_id"],
                "agent_name": row["agent_name"],
                "approval": None,
                "handoff": public,
            }
        )
    for row in failures:
        public = service.to_public(row)
        verb = "expired" if row["state"] == "expired" else "failed"
        rows.append(
            {
                "key": f"failure:{row['id']}",
                "kind": "failure",
                "title": f"{public['display_id']} {verb}: {row['title']}",
                "detail": row["error"] or "",
                "created_at": row["finished_at"] or row["updated_at"],
                "handoff_id": row["id"],
                "thread_id": row["thread_id"],
                "agent_id": row["agent_id"],
                "agent_name": row["agent_name"],
                "approval": None,
                "handoff": public,
            }
        )

    folded = fold(rows)
    return {
        "items": folded["ordered"],
        "counts": {
            "approval": len(approvals),
            "question": len(questions),
            "failure": len(failures),
            "total": len(rows),
        },
        "visible": folded["visible"],
        "hidden": folded["hidden"],
    }
