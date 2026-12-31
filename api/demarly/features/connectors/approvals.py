"""Human gates: connector writes and connector requests.

Statuses: `pending -> approved -> executed | failed`, `pending -> rejected`, `pending -> expired`.
Every decision is a compare-and-set on `status = 'pending'`, so a double click (or two tabs)
executes a write once. On approve Demarly runs the stored call synchronously through the provider;
the agent never retries. The outcome is stored, published as `approval` on the `tenant` topic, and
posted to the handoff when the approval has one.

A `connector_request` needs no decision once its app is connected: it moves straight from
`pending` to `executed` (`resolve_connected_requests`). Nothing runs and nothing is granted.

`approved` is a transient state while the call runs. If the process dies in between, the row stays
`approved` and is never re-run automatically (a write that may have happened is not repeated).
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any
from uuid import UUID

from demarly import db
from demarly.activity import log_activity
from demarly.core import services
from demarly.errors import BadRequest, Conflict, NotFound
from demarly.events import TOPIC_TENANT, publish
from demarly.ids import new_public_id

from . import catalog, service

logger = logging.getLogger("demarly.connectors.approvals")

KINDS = ("connector_write", "connector_request")
STATUSES = ("pending", "approved", "rejected", "executed", "failed", "expired")
DEFAULT_TTL = timedelta(days=7)
HANDOFF_NOTE = "demarly.features.handoffs.service.post_handoff_note"

_SELECT = """
    SELECT a.id, a.tenant_id, a.public_id, a.kind, a.link_id, a.agent_id, a.handoff_id, a.title, a.summary,
           a.payload, a.status, a.result, a.error, a.decided_by, a.decided_at, a.expires_at, a.created_at,
           l.label AS link_label
    FROM approvals a
    LEFT JOIN agent_links l ON l.tenant_id = a.tenant_id AND l.id = a.link_id
"""


def approval_out(row: dict[str, Any]) -> dict[str, Any]:
    def iso(value: Any) -> str | None:
        return value.isoformat() if value is not None else None

    def sid(value: Any) -> str | None:
        return str(value) if value is not None else None

    return {
        "id": str(row["id"]),
        "public_id": row["public_id"],
        "kind": row["kind"],
        "title": row["title"],
        "summary": row.get("summary") or row["title"],
        "payload": row.get("payload") or {},
        "status": row["status"],
        "result": row.get("result"),
        "error": row.get("error"),
        "link_id": sid(row.get("link_id")),
        "link_label": row.get("link_label"),
        "agent_id": sid(row.get("agent_id")),
        "handoff_id": sid(row.get("handoff_id")),
        "created_at": iso(row["created_at"]),
        "decided_at": iso(row.get("decided_at")),
        "expires_at": iso(row.get("expires_at")),
    }


async def _load(tenant_id: UUID, approval_id: UUID) -> dict[str, Any] | None:
    return await db.fetchrow(f"{_SELECT} WHERE a.tenant_id = $1 AND a.id = $2", tenant_id, approval_id)


async def _publish(tenant_id: UUID, row: dict[str, Any]) -> dict[str, Any]:
    out = approval_out(row)
    await publish(tenant_id, TOPIC_TENANT, {"approval": out}, event="approval")
    return out


async def create_approval(
    tenant_id: UUID,
    *,
    kind: str,
    title: str,
    payload: dict,
    link_id: UUID | None = None,
    agent_id: UUID | None = None,
    handoff_id: UUID | None = None,
    summary: str | None = None,
    ttl: timedelta | None = DEFAULT_TTL,
) -> dict:
    """Create a pending approval, publish it and return it (API `Approval` shape)."""
    if kind not in KINDS:
        raise BadRequest(f"Unknown approval kind: {kind}.", details={"allowed": list(KINDS)})
    title = (title or "").strip()[:200] or "Approval needed"
    # A request can wait behind activation. now() predates the lock and would backdate the card.
    row = await db.fetchrow(
        """
        INSERT INTO approvals (tenant_id, public_id, kind, link_id, agent_id, handoff_id, title, summary, payload,
                               status, created_at, updated_at, expires_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'pending',
                statement_timestamp(), statement_timestamp(), statement_timestamp() + $10::interval)
        RETURNING id
        """,
        tenant_id,
        new_public_id("apr"),
        kind,
        link_id,
        agent_id,
        handoff_id,
        title,
        (summary or title).strip()[:300],
        payload or {},
        ttl,
    )
    assert row is not None
    full = await _load(tenant_id, row["id"])
    assert full is not None
    await log_activity(
        tenant_id,
        actor_type="link" if link_id else "system",
        actor_id=link_id,
        action="approval.requested",
        entity_type="approval",
        entity_id=full["public_id"],
        details={"kind": kind, "tool": (payload or {}).get("tool"), "toolkit": (payload or {}).get("toolkit")},
    )
    return await _publish(tenant_id, full)


async def get_approval(tenant_id: UUID, approval_id: UUID) -> dict | None:
    row = await _load(tenant_id, approval_id)
    return approval_out(row) if row else None


async def get_for_link(tenant_id: UUID, link_id: UUID, public_id: str) -> dict | None:
    """An approval created by this link, by its public id. Another link's approval is invisible."""
    row = await db.fetchrow(
        f"{_SELECT} WHERE a.tenant_id = $1 AND a.link_id = $2 AND a.public_id = $3", tenant_id, link_id, public_id
    )
    return approval_out(row) if row else None


async def list_approvals(tenant_id: UUID, *, status: str | None = None, limit: int = 200) -> list[dict]:
    if status is not None and status not in STATUSES:
        raise BadRequest(f"Unknown approval status: {status}.", details={"allowed": list(STATUSES)})
    rows = await db.fetch(
        f"""{_SELECT}
        WHERE a.tenant_id = $1 AND ($2::text IS NULL OR a.status = $2)
        ORDER BY a.created_at DESC, a.id DESC
        LIMIT $3
        """,
        tenant_id,
        status,
        max(1, min(limit, 500)),
    )
    return [approval_out(r) for r in rows]


async def list_pending(tenant_id: UUID) -> list[dict]:
    """The needs-you list: pending and not yet expired, oldest first."""
    rows = await db.fetch(
        f"""{_SELECT}
        WHERE a.tenant_id = $1 AND a.status = 'pending' AND (a.expires_at IS NULL OR a.expires_at > now())
        ORDER BY a.created_at, a.id
        """,
        tenant_id,
    )
    return [approval_out(r) for r in rows]


async def _finish(tenant_id: UUID, approval_id: UUID, status: str, result: Any, error: str | None) -> dict[str, Any]:
    await db.execute(
        """
        UPDATE approvals SET status = $3, result = $4, error = $5, updated_at = now()
        WHERE tenant_id = $1 AND id = $2 AND status = 'approved'
        """,
        tenant_id,
        approval_id,
        status,
        result,
        error,
    )
    row = await _load(tenant_id, approval_id)
    assert row is not None
    return row


async def _run_connector_write(tenant_id: UUID, row: dict[str, Any], decided_by: UUID) -> tuple[str, Any, str | None]:
    payload = row.get("payload") or {}
    toolkit, slug = payload.get("toolkit"), str(payload.get("tool") or "")
    arguments = payload.get("arguments") or {}
    conn = await service.get_connection_by_toolkit(tenant_id, toolkit) if toolkit else None
    if conn is None or conn["status"] != "active":
        return "failed", None, "The app is no longer connected."
    try:
        tools = await service._provider_tools(toolkit)
    except Exception:
        return "failed", None, "The connector provider could not be reached."
    tool = next((t for t in tools if t.slug == slug.upper()), None)
    if tool is None:
        return "failed", None, f"The tool {slug} is no longer available."
    try:
        outcome = await service.execute_tool(
            tenant_id, tool, conn, arguments, actor_type="user", actor_id=decided_by, via="approval"
        )
    except Exception:
        logger.exception("approved call %s failed unexpectedly", row["public_id"])
        return "failed", None, "Execution failed unexpectedly."
    if outcome.successful:
        return "executed", service.bound_result(outcome.data), None
    return "failed", None, (outcome.error or "The connected app rejected the call.")[:500]


async def _connector_request_outcome(tenant_id: UUID, row: dict[str, Any]) -> tuple[str, Any, str | None]:
    toolkit = (row.get("payload") or {}).get("toolkit")
    canonical = catalog.ALIASES.get(toolkit, toolkit)
    conn = await service.get_connection_by_toolkit(tenant_id, canonical) if canonical else None
    return (
        "executed",
        {"acknowledged": True, "toolkit": toolkit, "connected": bool(conn and conn["status"] == "active")},
        None,
    )


async def lock_requests(tenant_id: UUID) -> None:
    """Serialise filing and resolving a tenant's connector requests (needs an open transaction)."""
    await db.advisory_xact_lock(f"connector_request:{tenant_id}")


async def resolve_connected_requests(
    tenant_id: UUID | None = None,
    toolkit: str | None = None,
    *,
    decided_by: UUID | None = None,
) -> int:
    """Close only requests filed before activation. Later capability requests stay pending."""
    if tenant_id is None:
        # Recheck each workspace under the same lock as activation and disconnect.
        tenants = await db.fetch(
            """
            SELECT DISTINCT a.tenant_id FROM approvals a
            JOIN tenant_connections c ON c.tenant_id = a.tenant_id AND c.status = 'active'
              AND c.provider = coalesce($1::jsonb ->> (a.payload ->> 'toolkit'), a.payload ->> 'toolkit')
            WHERE a.kind = 'connector_request' AND a.status = 'pending' AND a.created_at <= c.connected_at
            """,
            catalog.ALIASES,
        )
        count = 0
        for tenant in tenants:
            count += await resolve_connected_requests(tenant["tenant_id"], toolkit, decided_by=decided_by)
        return count

    async with db.transaction():
        await lock_requests(tenant_id)
        rows = await db.fetch(
            """
            UPDATE approvals a SET status = 'executed', decided_by = $3,
                decided_at = statement_timestamp(), updated_at = statement_timestamp(),
                result = jsonb_build_object('acknowledged', true, 'toolkit', c.provider, 'connected', true)
            FROM tenant_connections c
            WHERE a.kind = 'connector_request' AND a.status = 'pending'
              AND (a.expires_at IS NULL OR a.expires_at > statement_timestamp())
              AND c.tenant_id = a.tenant_id AND c.status = 'active'
              AND c.provider = coalesce($4::jsonb ->> (a.payload ->> 'toolkit'), a.payload ->> 'toolkit')
              AND a.tenant_id = $1 AND ($2::text IS NULL OR c.provider = $2)
              AND a.created_at <= c.connected_at
            RETURNING a.id
            """,
            tenant_id,
            toolkit,
            decided_by,
            catalog.ALIASES,
        )
        resolved = []
        for r in rows:
            full = await _load(tenant_id, r["id"])
            assert full is not None
            await log_activity(
                tenant_id,
                actor_type="user" if decided_by else "system",
                actor_id=decided_by,
                action="approval.executed",
                entity_type="approval",
                entity_id=full["public_id"],
                details={"kind": full["kind"], "toolkit": (full.get("result") or {}).get("toolkit")},
            )
            resolved.append(await _publish(tenant_id, full))
    for out in resolved:
        await _post_handoff_note(tenant_id, out)
    return len(resolved)


def write_warning(row: dict[str, Any]) -> str | None:
    """Give agents the same guidance whether they poll a request or read a handoff."""
    if row["kind"] == "connector_write" and row["status"] in {"approved", "failed"}:
        return (
            "No successful result is recorded. The app may have applied the change. "
            "Do not repeat the write. Ask the owner to check the connected app first."
        )
    return None


async def _post_handoff_note(tenant_id: UUID, out: dict[str, Any]) -> None:
    if not out.get("handoff_id") or not services.available(HANDOFF_NOTE):
        return
    data = {
        "approval_id": out["id"],
        "request_id": out["public_id"],
        "kind": out["kind"],
        "status": out["status"],
        "tool": (out.get("payload") or {}).get("tool"),
        "result": out.get("result"),
        "error": out.get("error"),
    }
    if warning := write_warning(out):
        data["note"] = warning
    try:
        await services.call(HANDOFF_NOTE, tenant_id, UUID(out["handoff_id"]), kind="approval", data=data)
    except Exception:
        if out["status"] == "approved":
            raise  # Roll back the claim. No provider call has happened yet.
        logger.exception("could not post approval %s to its handoff", out["public_id"])


async def decide_approval(tenant_id: UUID, approval_id: UUID, *, approve: bool, decided_by: UUID) -> dict:
    """Approve (and execute) or reject. Raises Conflict when the approval is no longer pending."""
    # Commit the warning with the claim, before any provider side effect. An interrupted
    # process cannot post a final outcome, and a second decision must never rerun the call.
    async with db.transaction():
        claimed = await db.fetchrow(
            """
            UPDATE approvals SET status = $3, decided_by = $4, decided_at = now(), updated_at = now()
            WHERE tenant_id = $1 AND id = $2 AND status = 'pending' AND (expires_at IS NULL OR expires_at > now())
            RETURNING id
            """,
            tenant_id,
            approval_id,
            "approved" if approve else "rejected",
            decided_by,
        )
        row = await _load(tenant_id, approval_id)
        if claimed and approve and row and row["kind"] == "connector_write":
            await _post_handoff_note(tenant_id, await _publish(tenant_id, row))

    if row is None:
        raise NotFound("Approval not found.")
    if claimed is None:
        if row["status"] == "pending":  # past its expiry
            await expire_overdue(tenant_id)
            raise Conflict("This approval has expired.", code="approval_expired")
        raise Conflict(
            f"This approval is already {row['status']}.",
            code="already_decided",
            details={"status": row["status"]},
        )

    if approve:
        if row["kind"] == "connector_write":
            status, result, error = await _run_connector_write(tenant_id, row, decided_by)
        else:
            status, result, error = await _connector_request_outcome(tenant_id, row)
        row = await _finish(tenant_id, approval_id, status, result, error)
    await log_activity(
        tenant_id,
        actor_type="user",
        actor_id=decided_by,
        action=f"approval.{row['status']}",
        entity_type="approval",
        entity_id=row["public_id"],
        details={"kind": row["kind"], "tool": (row.get("payload") or {}).get("tool")},
    )
    out = await _publish(tenant_id, row)
    await _post_handoff_note(tenant_id, out)
    return out


async def expire_overdue(tenant_id: UUID | None = None) -> int:
    """Move pending approvals past their expiry to `expired` (one tenant, or all when None)."""
    rows = await db.fetch(
        """
        UPDATE approvals SET status = 'expired', updated_at = now()
        WHERE status = 'pending' AND expires_at IS NOT NULL AND expires_at <= now()
          AND ($1::uuid IS NULL OR tenant_id = $1)
        RETURNING id, tenant_id
        """,
        tenant_id,
    )
    for r in rows:
        full = await _load(r["tenant_id"], r["id"])
        if full is not None:
            out = await _publish(r["tenant_id"], full)
            await _post_handoff_note(r["tenant_id"], out)
    return len(rows)
