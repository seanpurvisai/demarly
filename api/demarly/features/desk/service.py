"""Threads and messages.

`messages.seq` comes from the gapless allocator on `threads.last_message_seq`: the UPDATE that
takes the next number holds the thread's row lock until commit, so numbers have no holes and commit
in order. That is what lets the thread event stream resume exactly from a sequence number.

A message that concerns a handoff stores `data.handoff_id`. Whenever messages are read or
published, `data.handoff` is filled with the handoff as it is now, so a card in the thread is
current on load; live changes arrive as `handoff` events on the thread topic.

Posting a user message stores it and queues the `desk.route` job, which calls the router
(`demarly.features.desk.routing.route_message`) when that package is installed and the built-in
`fallback` otherwise.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from uuid import UUID

from demarly import db
from demarly.core import services
from demarly.errors import BadRequest, Conflict, NotFound
from demarly.events import TOPIC_TENANT, publish, thread_topic
from demarly.jobs import enqueue
from demarly.safety import sanitize_inline

logger = logging.getLogger("demarly.desk")

MESSAGE_KINDS = ("user", "orchestrator", "handoff", "result", "question", "approval", "choice", "system")
AUTHOR_TYPES = ("user", "orchestrator", "agent", "system")
HANDOFFS_GET_MANY = "demarly.features.handoffs.service.get_many"
ROUTER_HOOK = "demarly.features.desk.routing.route_message"
ROUTE_JOB = "desk.route"
MAX_TITLE = 200
MAX_BODY = 20_000

_THREAD_VIEW = """
    SELECT t.id, t.title, t.archived_at, t.last_message_seq, t.last_message_at, t.created_by,
           t.created_at, t.updated_at,
           (SELECT left(m.body, 160) FROM messages m
             WHERE m.tenant_id = t.tenant_id AND m.thread_id = t.id ORDER BY m.seq DESC LIMIT 1) AS preview,
           (SELECT count(*) FROM handoffs h
             WHERE h.tenant_id = t.tenant_id AND h.thread_id = t.id
               AND h.state NOT IN ('done', 'failed', 'cancelled', 'expired'))::int AS open_handoffs,
           (SELECT count(*) FROM handoffs h
             WHERE h.tenant_id = t.tenant_id AND h.thread_id = t.id AND h.state = 'needs_input')::int AS waiting_on_you
    FROM threads t
"""


# --------------------------------------------------------------------------------------------
# Threads
# --------------------------------------------------------------------------------------------


async def get_thread(tenant_id: UUID, thread_id: UUID) -> dict[str, Any] | None:
    return await db.fetchrow(f"{_THREAD_VIEW} WHERE t.tenant_id = $1 AND t.id = $2", tenant_id, thread_id)


async def _require_thread(tenant_id: UUID, thread_id: UUID) -> dict[str, Any]:
    thread = await get_thread(tenant_id, thread_id)
    if thread is None:
        raise NotFound("Thread not found.")
    return thread


async def list_threads(tenant_id: UUID, *, archived: str = "false", limit: int = 100) -> list[dict[str, Any]]:
    """Most recently active first. `archived`: "false" (default), "true" or "all"."""
    if archived not in ("false", "true", "all"):
        raise BadRequest("archived must be false, true or all.")
    return await db.fetch(
        f"""
        {_THREAD_VIEW}
        WHERE t.tenant_id = $1
          AND ($2 = 'all' OR ($2 = 'true') = (t.archived_at IS NOT NULL))
        ORDER BY coalesce(t.last_message_at, t.created_at) DESC, t.id
        LIMIT $3
        """,
        tenant_id,
        archived,
        max(1, min(limit, 500)),
    )


async def _publish_thread(tenant_id: UUID, thread: dict[str, Any]) -> None:
    payload = {"thread": thread}
    await publish(tenant_id, thread_topic(thread["id"]), payload, event="thread")
    await publish(tenant_id, TOPIC_TENANT, payload, event="thread")


async def create_thread(tenant_id: UUID, *, title: str = "", created_by: UUID | None = None) -> dict[str, Any]:
    async with db.transaction():
        thread_id = await db.fetchval(
            "INSERT INTO threads (tenant_id, title, created_by) VALUES ($1, $2, $3) RETURNING id",
            tenant_id,
            title.strip()[:MAX_TITLE],
            created_by,
        )
        thread = await _require_thread(tenant_id, thread_id)
        await _publish_thread(tenant_id, thread)
    return thread


async def update_thread(
    tenant_id: UUID, thread_id: UUID, *, title: str | None = None, archived: bool | None = None
) -> dict[str, Any]:
    """Rename and/or archive (or restore) a thread."""
    if title is not None and not title.strip():
        raise BadRequest("A thread title cannot be empty.")
    async with db.transaction():
        changed = await db.execute_count(
            """
            UPDATE threads SET
                title = coalesce($3, title),
                archived_at = CASE WHEN $4::boolean IS NULL THEN archived_at
                                   WHEN $4 THEN coalesce(archived_at, now()) ELSE NULL END
            WHERE tenant_id = $1 AND id = $2
            """,
            tenant_id,
            thread_id,
            title.strip()[:MAX_TITLE] if title is not None else None,
            archived,
        )
        if not changed:
            raise NotFound("Thread not found.")
        thread = await _require_thread(tenant_id, thread_id)
        await _publish_thread(tenant_id, thread)
    return thread


# --------------------------------------------------------------------------------------------
# Messages
# --------------------------------------------------------------------------------------------


def _handoff_id_of(row: dict[str, Any]) -> UUID | None:
    raw = (row.get("data") or {}).get("handoff_id")
    if not raw:
        return None
    try:
        return UUID(str(raw))
    except ValueError:
        return None


async def _hydrate(tenant_id: UUID, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Public message shapes, with `data.handoff` filled in for messages about a handoff."""
    ids = [hid for hid in (_handoff_id_of(row) for row in rows) if hid is not None]
    handoffs: dict[UUID, dict[str, Any]] = {}
    if ids and services.available(HANDOFFS_GET_MANY):
        handoffs = await services.call(HANDOFFS_GET_MANY, tenant_id, ids)
    out = []
    for row in rows:
        data = dict(row["data"] or {})
        handoff_id = _handoff_id_of(row)
        if handoff_id is not None:
            data["handoff"] = handoffs.get(handoff_id)
        out.append(
            {
                "id": row["id"],
                "thread_id": row["thread_id"],
                "seq": row["seq"],
                "kind": row["kind"],
                "author_type": row["author_type"],
                "author_id": row["author_id"],
                "body": row["body"],
                "data": data,
                "created_at": row["created_at"],
            }
        )
    return out


async def append_message(
    tenant_id: UUID,
    thread_id: UUID,
    *,
    kind: str,
    body: str = "",
    data: dict | None = None,
    author_type: str = "system",
    author_id: UUID | None = None,
) -> dict:
    """Append a message to a thread: assigns the next `seq` and publishes it on `thread:<id>`.

    Joins the caller's transaction when there is one; the event is then delivered on commit. Put
    `handoff_id` in `data` for a message about a handoff and readers get the live handoff in
    `data.handoff`. Appending never routes: only `post_user_message` does.
    """
    if kind not in MESSAGE_KINDS:
        raise BadRequest(f"Unknown message kind: {kind}.", details={"allowed": list(MESSAGE_KINDS)})
    if author_type not in AUTHOR_TYPES:
        raise BadRequest(f"Unknown author type: {author_type}.", details={"allowed": list(AUTHOR_TYPES)})
    stored = {k: v for k, v in (data or {}).items() if k != "handoff"}  # the snapshot is added on read
    async with db.transaction():
        seq = await db.fetchval(
            """
            UPDATE threads SET last_message_seq = last_message_seq + 1, last_message_at = now()
            WHERE tenant_id = $1 AND id = $2
            RETURNING last_message_seq
            """,
            tenant_id,
            thread_id,
        )
        if seq is None:
            raise NotFound("Thread not found.")
        row = await db.fetchrow(
            """
            INSERT INTO messages (tenant_id, thread_id, seq, kind, author_type, author_id, body, data)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            RETURNING *
            """,
            tenant_id,
            thread_id,
            seq,
            kind,
            author_type,
            author_id,
            (body or "").replace("\x00", ""),
            stored,
        )
        assert row is not None
        message = (await _hydrate(tenant_id, [row]))[0]
        await publish(tenant_id, thread_topic(thread_id), {"message": message}, event="message", seq=seq)
        await publish(
            tenant_id,
            TOPIC_TENANT,
            {"thread_id": thread_id, "seq": seq, "kind": kind, "at": row["created_at"]},
            event="thread.activity",
        )
    return message


async def list_messages(tenant_id: UUID, thread_id: UUID, *, after: int = 0, limit: int = 500) -> list[dict[str, Any]]:
    """Messages with `seq > after`, oldest first."""
    rows = await db.fetch(
        """
        SELECT * FROM messages
        WHERE tenant_id = $1 AND thread_id = $2 AND seq > $3
        ORDER BY seq
        LIMIT $4
        """,
        tenant_id,
        thread_id,
        after,
        max(1, min(limit, 1000)),
    )
    return await _hydrate(tenant_id, rows)


async def get_message(tenant_id: UUID, message_id: UUID) -> dict[str, Any] | None:
    row = await db.fetchrow("SELECT * FROM messages WHERE tenant_id = $1 AND id = $2", tenant_id, message_id)
    return (await _hydrate(tenant_id, [row]))[0] if row is not None else None


async def thread_summary(tenant_id: UUID, thread_id: UUID, *, before: datetime | None = None, limit: int = 8) -> str:
    """A short plain-text recap of a thread for an agent that was not in it: the last few user,
    orchestrator and result messages, oldest first. The router may supply a better one in a
    handoff's `context.thread_summary`."""
    rows = await db.fetch(
        """
        SELECT m.kind, m.body, h.agent_name FROM messages m
        LEFT JOIN handoffs h ON m.kind = 'result' AND h.tenant_id = m.tenant_id AND h.thread_id = m.thread_id
          AND h.id::text = m.data->>'handoff_id' AND h.agent_id = m.author_id
        WHERE m.tenant_id = $1 AND m.thread_id = $2 AND m.kind IN ('user', 'orchestrator', 'result')
          AND m.body <> '' AND ($3::timestamptz IS NULL OR m.created_at <= $3)
        ORDER BY m.seq DESC
        LIMIT $4
        """,
        tenant_id,
        thread_id,
        before,
        limit,
    )
    labels = {"user": "User", "orchestrator": "Orchestrator", "result": "Result"}
    lines = []
    for row in reversed(rows):
        text = " ".join(row["body"].split())
        label = labels[row["kind"]]
        if row["agent_name"]:
            label = f"Result from {sanitize_inline(row['agent_name'], 100)}"
        lines.append(f"{label}: {text[:400]}{'...' if len(text) > 400 else ''}")
    return "\n".join(lines)


# --------------------------------------------------------------------------------------------
# User messages and routing
# --------------------------------------------------------------------------------------------


async def post_user_message(
    tenant_id: UUID, thread_id: UUID, *, text: str, user_id: UUID | None = None
) -> dict[str, Any]:
    """Store what the user typed, then route it in the background. Returns the stored message;
    whatever routing produces (a handoff card, an orchestrator reply) arrives on the thread stream."""
    text = (text or "").replace("\x00", "").strip()
    if not text:
        raise BadRequest("The message is empty.")
    if len(text) > MAX_BODY:
        raise BadRequest(f"The message is longer than {MAX_BODY} characters.")
    thread = await _require_thread(tenant_id, thread_id)
    if thread["archived_at"] is not None:
        raise Conflict("This thread is archived. Restore it to continue.", code="thread_archived")
    async with db.transaction():
        message = await append_message(
            tenant_id, thread_id, kind="user", body=text, author_type="user", author_id=user_id
        )
        if not thread["title"]:
            first_line = text.splitlines()[0].strip()
            title = first_line[:80] + ("..." if len(first_line) > 80 else "")
            await db.execute(
                "UPDATE threads SET title = $3 WHERE tenant_id = $1 AND id = $2 AND title = ''",
                tenant_id,
                thread_id,
                title,
            )
            await _publish_thread(tenant_id, await _require_thread(tenant_id, thread_id))
        await enqueue(
            ROUTE_JOB,
            {"thread_id": str(thread_id), "message_id": str(message["id"])},
            tenant_id=tenant_id,
            dedupe_key=str(message["id"]),
        )
    return message


async def run_routing(tenant_id: UUID, thread_id: UUID, message_id: UUID) -> None:
    """Body of the `desk.route` job: hand one stored user message to the router.

    The router package provides `demarly.features.desk.routing.route_message(tenant_id, thread_id,
    message)`; without it the built-in fallback runs. A router that raises does not lose the
    message: the user is told in the thread and nothing is retried.
    """
    from . import fallback  # late: fallback imports this module

    message = await get_message(tenant_id, message_id)
    if message is None or message["thread_id"] != thread_id or message["kind"] != "user":
        return
    if message["data"].get("review"):
        return  # Directed reviews already have a ticket and must never be parsed for mentions.
    try:
        if services.available(ROUTER_HOOK):
            await services.call(ROUTER_HOOK, tenant_id, thread_id, message)
        else:
            await fallback.route_message(tenant_id, thread_id, message)
    except Exception:
        logger.exception("routing failed for message %s", message_id)
        await append_message(
            tenant_id,
            thread_id,
            kind="system",
            body="Routing encountered an internal error. Check the thread for any handoff that was created.",
            data={"reply_to": str(message_id), "notice": "routing_failed"},
        )
