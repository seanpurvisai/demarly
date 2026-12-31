"""Handoff lifecycle.

A handoff is one row in `handoffs`. It only changes state through `transition`, which is a
compare-and-set on `state_version` inside a transaction: the UPDATE names the version it read, so
of two racers exactly one wins and the other gets `StaleState`. The same UPDATE allocates the next
`handoff_events.seq` from `last_event_seq`, so the event log is gapless and commits in order. Every
transition appends a `state` event and publishes on `handoff:<id>`, on `thread:<id>` when the
handoff belongs to a thread, and on `tenant`.

Sending lives in `dispatch.py`; what agents may do lives in `tools.py`. Time is passed in (`now=`)
wherever a lease is read or written, so tests control the clock.

Functions return the public shape (`to_public`) unless their name starts with an underscore or the
docstring says "row".
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from demarly import db
from demarly.activity import log_activity
from demarly.adapters.base import Usage
from demarly.core import services
from demarly.errors import BadRequest, Conflict, NotFound
from demarly.events import TOPIC_TENANT, handoff_topic, publish, thread_topic
from demarly.ids import new_public_id, next_number
from demarly.jobs import enqueue

from .states import (
    ACCEPT_WINDOW,
    ACCEPTED,
    ACTIVE_STATES,
    CANCELLED,
    DONE,
    EVENT_KINDS,
    EXPIRED,
    FAILED,
    FORWARD_CHAIN,
    HELD_STATES,
    LEASE_CAP,
    LEASE_DURATION,
    MAX_REQUEUES,
    NEEDS_INPUT,
    OPEN_STATES,
    QUEUED,
    SENT,
    STATES,
    STOP_ACK_WINDOW,
    STOP_REQUESTED,
    TERMINAL_STATES,
    TRANSITIONS,
    WORKING,
)

logger = logging.getLogger("demarly.handoffs")

DESK_APPEND = "demarly.features.desk.service.append_message"
DESK_SUMMARY = "demarly.features.desk.service.thread_summary"
AGENT_STATUS = "demarly.features.agents.service.set_agent_status"
DISPATCH_JOB = "handoffs.dispatch"
NUDGE_JOB = "handoffs.nudge"

CREATED_BY_TYPES = ("user", "orchestrator", "agent", "system")
MAX_TITLE = 200
MAX_BRIEF = 40_000
MAX_TEXT = 20_000
STOP_NOTE = "Stop requested. The agent may still be working in its own app."


class IllegalTransition(Conflict):
    code = "illegal_transition"


class StaleState(Conflict):
    """Someone else changed the handoff first. Read it again and decide again."""

    code = "stale_state"


class HandoffClosed(Conflict):
    code = "handoff_closed"


class HandoffStopped(Conflict):
    code = "handoff_cancelled"


def utcnow() -> datetime:
    return datetime.now(UTC)


# --------------------------------------------------------------------------------------------
# Shapes
# --------------------------------------------------------------------------------------------


def as_record(value: Any) -> dict[str, Any]:
    """Copy an approval or agent card supplied by another feature."""
    if isinstance(value, dict):
        return dict(value)
    if hasattr(value, "model_dump"):
        return value.model_dump()
    return dict(vars(value))


def display_id(row: dict[str, Any]) -> str:
    number = row.get("number")
    return f"HO-{number:04d}" if number else row["public_id"]


def _agent_label(row: dict[str, Any]) -> str:
    return row.get("agent_name") or "The agent"


def to_public(row: dict[str, Any]) -> dict[str, Any]:
    """The `Handoff` type of docs/build/API-orchestration.md. Values stay Python-native."""
    question = None
    if row["question_id"]:
        question = {
            "id": row["question_id"],
            "text": row["question"],
            "asked_at": row["question_at"],
            "answer": row["answer"],
            "answered_at": row["answered_at"],
        }
    progress = None
    if row["progress_note"]:
        progress = {"text": row["progress_note"], "at": row["progress_at"]}
    context = row["context"] or {}
    citations = context.get("citations")
    cost = row["cost_usd"]
    return {
        "id": row["id"],
        "public_id": row["public_id"],
        "number": row["number"],
        "display_id": display_id(row),
        "thread_id": row["thread_id"],
        "agent_id": row["agent_id"],
        "agent_name": row["agent_name"],
        "link_id": row["link_id"],
        "title": row["title"],
        "brief": row["brief"],
        "context": context,
        "citations": [str(c) for c in citations] if isinstance(citations, list) else [],
        "state": row["state"],
        "state_version": row["state_version"],
        "open": row["state"] in OPEN_STATES,
        "status_note": row["status_note"],
        "progress": progress,
        "question": question,
        "follow_up_count": row["follow_up_count"],
        "pending_follow_ups": row["follow_ups_pending"],
        "result": row["result"],
        "error": row["error"],
        "usage": row["usage"],
        "cost_usd": float(cost) if cost is not None else None,
        "cost_status": row["cost_status"],
        "wake": row["wake_status"],
        "lease_expires_at": row["lease_expires_at"],
        "sent_at": row["sent_at"],
        "accepted_at": row["accepted_at"],
        "finished_at": row["finished_at"],
        "stop_requested_at": row["stop_requested_at"],
        "acknowledged_at": row["acknowledged_at"],
        "created_by_type": row["created_by_type"],
        "created_by_id": row["created_by_id"],
        "last_event_seq": row["last_event_seq"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def event_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "handoff_id": row["handoff_id"],
        "seq": row["seq"],
        "kind": row["kind"],
        "data": row["data"] or {},
        "created_at": row["created_at"],
    }


# --------------------------------------------------------------------------------------------
# Reads
# --------------------------------------------------------------------------------------------


async def _row(tenant_id: UUID, handoff_id: UUID, *, lock: bool = False) -> dict[str, Any] | None:
    sql = "SELECT * FROM handoffs WHERE tenant_id = $1 AND id = $2"
    return await db.fetchrow(sql + (" FOR UPDATE" if lock else ""), tenant_id, handoff_id)


async def _require(tenant_id: UUID, handoff_id: UUID, *, lock: bool = False) -> dict[str, Any]:
    row = await _row(tenant_id, handoff_id, lock=lock)
    if row is None:
        raise NotFound("Handoff not found.")
    return row


async def get_handoff(tenant_id: UUID, handoff_id: UUID) -> dict[str, Any] | None:
    row = await _row(tenant_id, handoff_id)
    return to_public(row) if row is not None else None


async def get_many(tenant_id: UUID, handoff_ids: list[UUID]) -> dict[UUID, dict[str, Any]]:
    """Public shapes by id, for hydrating thread messages."""
    if not handoff_ids:
        return {}
    rows = await db.fetch(
        "SELECT * FROM handoffs WHERE tenant_id = $1 AND id = ANY($2::uuid[])", tenant_id, list(set(handoff_ids))
    )
    return {row["id"]: to_public(row) for row in rows}


async def resolve_ref(tenant_id: UUID, ref: str) -> UUID | None:
    """A handoff id from what a URL carries: the uuid or the public id (`ho_...`)."""
    try:
        candidate = UUID(ref)
    except ValueError:
        return await db.fetchval("SELECT id FROM handoffs WHERE tenant_id = $1 AND public_id = $2", tenant_id, ref)
    return await db.fetchval("SELECT id FROM handoffs WHERE tenant_id = $1 AND id = $2", tenant_id, candidate)


def parse_states(value: str | None) -> list[str] | None:
    """`state=working,needs_input`, or the aliases `open` and `closed`."""
    if not value:
        return None
    wanted: list[str] = []
    for part in (p.strip() for p in value.split(",")):
        if not part:
            continue
        if part == "open":
            wanted.extend(s for s in STATES if s in OPEN_STATES)
        elif part == "closed":
            wanted.extend(s for s in STATES if s in TERMINAL_STATES)
        elif part in STATES:
            wanted.append(part)
        else:
            raise BadRequest(f"Unknown handoff state: {part}.", details={"allowed": [*STATES, "open", "closed"]})
    return sorted(set(wanted))


async def list_handoffs(
    tenant_id: UUID,
    *,
    states: list[str] | None = None,
    agent_id: UUID | None = None,
    thread_id: UUID | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Newest first."""
    rows = await db.fetch(
        """
        SELECT * FROM handoffs
        WHERE tenant_id = $1
          AND ($2::text[] IS NULL OR state = ANY($2::text[]))
          AND ($3::uuid IS NULL OR agent_id = $3)
          AND ($4::uuid IS NULL OR thread_id = $4)
        ORDER BY created_at DESC, number DESC
        LIMIT $5
        """,
        tenant_id,
        states,
        agent_id,
        thread_id,
        max(1, min(limit, 500)),
    )
    return [to_public(row) for row in rows]


async def list_events(tenant_id: UUID, handoff_id: UUID, *, after: int = 0, limit: int = 500) -> list[dict[str, Any]]:
    """Events with `seq > after`, oldest first."""
    rows = await db.fetch(
        """
        SELECT id, handoff_id, seq, kind, data, created_at FROM handoff_events
        WHERE tenant_id = $1 AND handoff_id = $2 AND seq > $3
        ORDER BY seq
        LIMIT $4
        """,
        tenant_id,
        handoff_id,
        after,
        max(1, min(limit, 2000)),
    )
    return [event_public(row) for row in rows]


async def list_follow_ups(tenant_id: UUID, handoff_id: UUID) -> list[dict[str, Any]]:
    return await db.fetch(
        """
        SELECT id, body AS text, created_at, delivered_at FROM handoff_follow_ups
        WHERE tenant_id = $1 AND handoff_id = $2
        ORDER BY created_at, id
        """,
        tenant_id,
        handoff_id,
    )


# --------------------------------------------------------------------------------------------
# Events and publishing
# --------------------------------------------------------------------------------------------


async def _publish_handoff(row: dict[str, Any], *, tenant_wide: bool = True) -> None:
    payload = {"handoff": to_public(row)}
    tenant_id = row["tenant_id"]
    await publish(tenant_id, handoff_topic(row["id"]), payload, event="handoff")
    if row["thread_id"] is not None:
        await publish(tenant_id, thread_topic(row["thread_id"]), payload, event="handoff")
    if tenant_wide:
        await publish(tenant_id, TOPIC_TENANT, payload, event="handoff")


async def _insert_event(tenant_id: UUID, handoff_id: UUID, seq: int, kind: str, data: dict[str, Any]) -> dict[str, Any]:
    row = await db.fetchrow(
        """
        INSERT INTO handoff_events (tenant_id, handoff_id, seq, kind, data) VALUES ($1, $2, $3, $4, $5)
        RETURNING id, handoff_id, seq, kind, data, created_at
        """,
        tenant_id,
        handoff_id,
        seq,
        kind,
        data,
    )
    assert row is not None
    event = event_public(row)
    await publish(tenant_id, handoff_topic(handoff_id), {"event": event}, event="event", seq=seq)
    return event


_SETTABLE = frozenset(
    {
        "lease_expires_at",
        "lease_cap_at",
        "sent_at",
        "accepted_at",
        "finished_at",
        "result",
        "error",
        "status_note",
        "dispatching_since",
        "dispatching_by",
        "requeue_count",
        "wake_status",
        "remote_id",
        "question_id",
        "question",
        "question_at",
        "answer",
        "answered_at",
        "answer_delivered_at",
        "answer_message_id",
        "progress_note",
        "progress_at",
        "stop_requested_at",
        "acknowledged_at",
    }
)


def _assignments(fields: dict[str, Any], args: list[Any]) -> str:
    """`, col = $n` for each field, appending the values to `args`."""
    parts = []
    for name, value in fields.items():
        if name not in _SETTABLE:
            raise ValueError(f"not a settable handoff column: {name}")
        args.append(value)
        parts.append(f", {name} = ${len(args)}")
    return "".join(parts)


async def append_event(
    tenant_id: UUID,
    handoff_id: UUID,
    kind: str,
    data: dict[str, Any] | None = None,
    *,
    renew_lease: bool = False,
    fields: dict[str, Any] | None = None,
    announce: bool = False,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Append one event (not a state change) and return it; None when the handoff is gone.

    `renew_lease` pushes the lease out by the lease duration, up to the cap, while the agent holds
    the handoff. `fields` updates columns in the same statement. `announce` also publishes the
    handoff itself (on its own topic and its thread, not tenant-wide).
    """
    if kind not in EVENT_KINDS or kind == "state":
        raise ValueError(f"not an appendable handoff event kind: {kind}")
    now = now or utcnow()
    args: list[Any] = [tenant_id, handoff_id]
    lease = ""
    if renew_lease:
        args.append(now + LEASE_DURATION)
        n = len(args)
        lease = (
            f", lease_expires_at = CASE WHEN state IN ('accepted', 'working') "
            f"THEN least(${n}::timestamptz, coalesce(lease_cap_at, ${n}::timestamptz)) ELSE lease_expires_at END"
        )
    extra = _assignments(fields or {}, args)
    async with db.transaction():
        row = await db.fetchrow(
            f"""
            UPDATE handoffs SET last_event_seq = last_event_seq + 1{lease}{extra}
            WHERE tenant_id = $1 AND id = $2
            RETURNING {"*" if announce else "last_event_seq"}
            """,
            *args,
        )
        if row is None:
            return None
        event = await _insert_event(tenant_id, handoff_id, row["last_event_seq"], kind, data or {})
        if announce:
            await _publish_handoff(row, tenant_wide=False)
    return event


async def _thread_message(
    row: dict[str, Any],
    *,
    kind: str,
    body: str,
    data: dict[str, Any] | None = None,
    author_type: str = "system",
    author_id: UUID | None = None,
) -> dict[str, Any] | None:
    """Append a message about this handoff to its thread, when it has one and Desk is installed."""
    if row["thread_id"] is None or not services.available(DESK_APPEND):
        return None
    return await services.call(
        DESK_APPEND,
        row["tenant_id"],
        row["thread_id"],
        kind=kind,
        body=body,
        data={"handoff_id": str(row["id"]), **(data or {})},
        author_type=author_type,
        author_id=author_id,
    )


# --------------------------------------------------------------------------------------------
# Transitions
# --------------------------------------------------------------------------------------------


def _entry_fields(current: dict[str, Any], to_state: str, now: datetime) -> dict[str, Any]:
    """Columns that entering a state always sets."""
    if to_state == SENT:
        return {
            "sent_at": now,
            "wake_status": "unknown",
            "lease_expires_at": now + ACCEPT_WINDOW,
            "dispatching_since": None,
            "dispatching_by": None,
            "status_note": None,
        }
    if to_state == QUEUED:  # an unaccepted send going back to the queue
        return {
            "lease_expires_at": None,
            "dispatching_since": None,
            "dispatching_by": None,
            "requeue_count": current["requeue_count"] + 1,
        }
    if to_state == ACCEPTED:
        return {
            "accepted_at": now,
            "lease_cap_at": now + LEASE_CAP,
            "lease_expires_at": now + LEASE_DURATION,
            "status_note": None,
        }
    if to_state == WORKING:
        cap = current["lease_cap_at"] or now + LEASE_CAP
        if current["state"] == NEEDS_INPUT:
            # Waiting for the user does not count against the agent: an answer always buys one full lease.
            cap = max(cap, now + LEASE_DURATION)
        return {"lease_cap_at": cap, "lease_expires_at": min(now + LEASE_DURATION, cap), "status_note": None}
    if to_state == NEEDS_INPUT:
        return {"lease_expires_at": None}  # the lease is suspended while the user is asked
    if to_state == STOP_REQUESTED:
        return {
            "stop_requested_at": now,
            "lease_expires_at": now + STOP_ACK_WINDOW,
            "dispatching_since": None,
            "dispatching_by": None,
        }
    if to_state in TERMINAL_STATES:
        return {"finished_at": now, "lease_expires_at": None, "dispatching_since": None, "dispatching_by": None}
    return {}


def _result_message(row: dict[str, Any]) -> dict[str, Any]:
    state = row["state"]
    result = row["result"] or {}
    data: dict[str, Any] = {"outcome": state}
    if state == DONE:
        summary = str(result.get("summary") or result.get("text") or "")
        data["summary"] = summary
        data["citations"] = result.get("citations") or []
        return {"body": summary or "Done.", "data": data, "author_type": "agent", "author_id": row["agent_id"]}
    data["error"] = row["error"]
    if state == CANCELLED:
        body = row["status_note"] or "Stopped."
    else:
        body = row["error"] or ("The handoff expired." if state == EXPIRED else "The handoff failed.")
    return {"body": body, "data": data, "author_type": "system", "author_id": None}


async def _record_usage_event(row: dict[str, Any]) -> None:
    """One `usage_events` row per handoff that was actually sent. Unknown stays NULL, never zero."""
    if row["sent_at"] is None:
        return
    usage = row["usage"] or {}
    await db.execute(
        """
        INSERT INTO usage_events (tenant_id, kind, provider, model, agent_id, link_id, handoff_id,
                                  input_tokens, output_tokens, cached_tokens, cost_usd, cost_status, idempotency_key)
        VALUES ($1, 'agent', $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
        ON CONFLICT (tenant_id, idempotency_key) WHERE idempotency_key IS NOT NULL DO NOTHING
        """,
        row["tenant_id"],
        usage.get("provider"),
        usage.get("model"),
        row["agent_id"],
        row["link_id"],
        row["id"],
        usage.get("input_tokens"),
        usage.get("output_tokens"),
        usage.get("cached_tokens"),
        row["cost_usd"],
        row["cost_status"],
        f"handoff:{row['id']}",
    )


async def _post_question(row: dict[str, Any]) -> None:
    await _thread_message(
        row,
        kind="question",
        body=row["question"] or "",
        data={"question_id": row["question_id"], "question": row["question"]},
        author_type="agent",
        author_id=row["agent_id"],
    )


async def _on_enter(previous: dict[str, Any], row: dict[str, Any]) -> None:
    """Side effects of a state change, inside the transition's transaction."""
    state = row["state"]
    if state == NEEDS_INPUT:
        await _post_question(row)
    if state in TERMINAL_STATES:
        await _thread_message(row, kind="result", **_result_message(row))
        await _record_usage_event(row)
        await log_activity(
            row["tenant_id"],
            actor_type="system",
            action=f"handoff.{state}",
            entity_type="handoff",
            entity_id=row["id"],
            details={"public_id": row["public_id"], "agent_id": str(row["agent_id"]) if row["agent_id"] else None},
        )
    held_slot = previous["state"] in (*ACTIVE_STATES, STOP_REQUESTED) or previous["dispatching_since"]
    if held_slot and state not in ACTIVE_STATES:
        # A slot came free: send the next one in this agent's queue.
        await kick_agent_queue(row["tenant_id"], row["agent_id"])


async def transition(
    tenant_id: UUID,
    handoff_id: UUID,
    to_state: str,
    *,
    expected_version: int | None = None,
    reason: str | None = None,
    fields: dict[str, Any] | None = None,
    event: dict[str, Any] | None = None,
    messages: list[dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Move a handoff to `to_state` and return the new **row**.

    Raises `IllegalTransition` when the move is not in the transition table and `StaleState` when
    the handoff changed since it was read (`expected_version`) or while this call was running.
    `fields` are extra columns for the same UPDATE, `event` is merged into the `state` event's data,
    and `messages` are thread messages (keyword arguments of `_thread_message`) appended in the same
    transaction.
    """
    now = now or utcnow()
    async with db.transaction():
        current = await _require(tenant_id, handoff_id)
        if expected_version is not None and current["state_version"] != expected_version:
            raise StaleState("The handoff changed in the meantime.", details={"state": current["state"]})
        if to_state not in TRANSITIONS[current["state"]]:
            raise IllegalTransition(
                f"A handoff cannot go from {current['state']} to {to_state}.",
                details={"from": current["state"], "to": to_state},
            )
        updates = {**_entry_fields(current, to_state, now), **(fields or {})}
        args: list[Any] = [tenant_id, handoff_id, current["state_version"], to_state]
        extra = _assignments(updates, args)
        row = await db.fetchrow(
            f"""
            UPDATE handoffs h
            SET state = $4, state_version = state_version + 1, last_event_seq = last_event_seq + 1,
                agent_name = coalesce(
                    (SELECT a.name FROM agents a WHERE a.tenant_id = h.tenant_id AND a.id = h.agent_id), h.agent_name)
                {extra}
            WHERE h.tenant_id = $1 AND h.id = $2 AND h.state_version = $3
            RETURNING h.*
            """,
            *args,
        )
        if row is None:
            raise StaleState("The handoff changed in the meantime.")
        data: dict[str, Any] = {"state": to_state, "from": current["state"]}
        if reason:
            data["reason"] = reason
        data.update(event or {})
        await _insert_event(tenant_id, handoff_id, row["last_event_seq"], "state", data)
        await _on_enter(current, row)
        for message in messages or []:
            await _thread_message(row, **message)
        await _publish_handoff(row)
    await sync_agent_status(tenant_id, row["agent_id"])
    return row


async def advance(
    tenant_id: UUID,
    handoff_id: UUID,
    target: str,
    *,
    reason: str | None = None,
    fields: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Walk forward along queued -> sent -> accepted -> working until `target`. Returns the **row**.

    Does nothing when the handoff is already at or past the target, or has left the forward path
    (asking, stopping, finished). `reason` and `fields` apply to the step that reaches the target.
    """
    if target not in FORWARD_CHAIN:
        raise ValueError(f"cannot advance to {target}")
    goal = FORWARD_CHAIN.index(target)
    for _ in range(8):
        row = await _require(tenant_id, handoff_id)
        if row["state"] not in FORWARD_CHAIN:
            return row
        position = FORWARD_CHAIN.index(row["state"])
        if position >= goal:
            return row
        step = FORWARD_CHAIN[position + 1]
        last = position + 1 == goal
        try:
            await transition(
                tenant_id,
                handoff_id,
                step,
                expected_version=row["state_version"],
                reason=reason if last else None,
                fields=fields if last else None,
                now=now,
            )
        except StaleState:
            continue
    return await _require(tenant_id, handoff_id)


async def finalize(
    tenant_id: UUID,
    handoff_id: UUID,
    to_state: str,
    *,
    result: dict[str, Any] | None = None,
    error: str | None = None,
    reason: str | None = None,
    status_note: str | None = None,
    now: datetime | None = None,
) -> tuple[dict[str, Any], bool]:
    """End a handoff. Returns `(row, changed)`.

    Terminal states are final: a handoff that already ended is returned unchanged. A result for a
    handoff that was only `queued` or `sent` first walks it to `accepted`, because a result is the
    agent's own call.
    """
    if to_state not in TERMINAL_STATES:
        raise ValueError(f"{to_state} is not a terminal state")
    for _ in range(8):
        row = await _require(tenant_id, handoff_id)
        if row["state"] in TERMINAL_STATES:
            return row, False
        if to_state not in TRANSITIONS[row["state"]]:
            if to_state == DONE and row["state"] in (QUEUED, SENT):
                await advance(tenant_id, handoff_id, ACCEPTED, now=now)
                continue
            return row, False
        fields: dict[str, Any] = {"status_note": status_note}
        if result is not None:
            fields["result"] = result
        if error is not None:
            fields["error"] = error
        event = {"error": error} if error else None
        try:
            done = await transition(
                tenant_id,
                handoff_id,
                to_state,
                expected_version=row["state_version"],
                reason=reason,
                fields=fields,
                event=event,
                now=now,
            )
        except StaleState:
            continue
        return done, True
    raise StaleState("The handoff kept changing; try again.")


# --------------------------------------------------------------------------------------------
# Agent status and queue
# --------------------------------------------------------------------------------------------


async def set_agent_status(tenant_id: UUID, agent_id: UUID, status: str) -> None:
    """Through the agents package when it is installed (it publishes the change), else directly."""
    if services.available(AGENT_STATUS):
        await services.call(AGENT_STATUS, tenant_id, agent_id, status)
        return
    await db.execute(
        "UPDATE agents SET status = $3 WHERE tenant_id = $1 AND id = $2 AND paused_at IS NULL AND status <> 'paused'",
        tenant_id,
        agent_id,
        status,
    )


async def sync_agent_status(tenant_id: UUID, agent_id: UUID | None) -> None:
    """Keep the agent's status in step with its handoffs: `needs_you` while one asks a question,
    `working` while it holds one, back to `ready` afterwards. Never touches a paused agent and
    never fails the caller."""
    if agent_id is None:
        return
    try:
        agent = await db.fetchrow(
            """
            SELECT a.status, bool_or(h.state = 'needs_input') AS asking, count(h.id) AS active
            FROM agents a
            LEFT JOIN handoffs h ON h.tenant_id = a.tenant_id AND h.agent_id = a.id
              AND h.state = ANY($3::text[]) AND h.accepted_at IS NOT NULL
              AND (h.lease_expires_at > now() OR (h.state = 'needs_input' AND h.lease_expires_at IS NULL))
            WHERE a.tenant_id = $1 AND a.id = $2 AND a.paused_at IS NULL AND a.status <> 'paused'
            GROUP BY a.status
            """,
            tenant_id,
            agent_id,
            sorted(HELD_STATES | {NEEDS_INPUT}),
        )
        if agent is None:
            return
        desired = "needs_you" if agent["asking"] else "working" if agent["active"] else "ready"
        current = agent["status"]
        if desired == current or (desired == "ready" and current not in ("working", "needs_you")):
            return
        await set_agent_status(tenant_id, agent_id, desired)
    except Exception:
        logger.exception("could not update the status of agent %s", agent_id)


async def mark_agent_present(tenant_id: UUID, agent: dict[str, Any]) -> None:
    """The agent just called in: it is not offline."""
    if agent["status"] != "offline" or agent["paused_at"] is not None:
        return
    try:
        await set_agent_status(tenant_id, agent["id"], "ready")
    except Exception:
        logger.exception("could not mark agent %s as ready", agent["id"])


async def kick_agent_queue(tenant_id: UUID, agent_id: UUID | None) -> None:
    """Queue a dispatch for the oldest waiting handoff of this agent, if there is one. The job
    decides whether it can actually go (paused, busy, ...)."""
    if agent_id is None:
        return
    head = await db.fetchval(
        """
        SELECT id FROM handoffs
        WHERE tenant_id = $1 AND agent_id = $2 AND state = 'queued' AND dispatching_since IS NULL
        ORDER BY created_at, number
        LIMIT 1
        """,
        tenant_id,
        agent_id,
    )
    if head is not None:
        await enqueue(DISPATCH_JOB, {"handoff_id": str(head)}, tenant_id=tenant_id, dedupe_key=str(head))


# --------------------------------------------------------------------------------------------
# Create, cancel, notes (SPEC §5)
# --------------------------------------------------------------------------------------------


def _clean(text: str | None, limit: int) -> str:
    return (text or "").replace("\x00", "").strip()[:limit]


async def create_handoff(
    tenant_id: UUID,
    *,
    agent_id: UUID,
    title: str,
    brief: str,
    context: dict[str, Any] | None = None,
    thread_id: UUID | None = None,
    created_by_type: str = "orchestrator",
    created_by_id: UUID | None = None,
    idempotency_key: str | None = None,
    before_ticket: Callable[[], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """Queue a handoff to one agent and start dispatching it.

    With `idempotency_key`, a second call with the same key returns the first handoff and changes
    nothing. `context` may carry `thread_summary` (text) and `citations` (knowledge citation ids);
    the agent receives both from `handoff_read`. The optional `before_ticket` hook lets Desk append
    a request immediately before its card, after acquiring the handoff counter in normal lock order.
    """
    title = _clean(title, MAX_TITLE)
    brief = _clean(brief, MAX_BRIEF)
    if not title:
        raise BadRequest("A handoff needs a title.")
    if created_by_type not in CREATED_BY_TYPES:
        raise BadRequest(f"Unknown created_by_type: {created_by_type}.", details={"allowed": list(CREATED_BY_TYPES)})
    idempotency_key = (idempotency_key or "").strip()[:200] or None

    async def existing() -> dict[str, Any] | None:
        if idempotency_key is None:
            return None
        return await db.fetchrow(
            "SELECT * FROM handoffs WHERE tenant_id = $1 AND idempotency_key = $2", tenant_id, idempotency_key
        )

    found = await existing()
    if found is not None:
        return to_public(found)

    agent = await db.fetchrow(
        "SELECT * FROM agents WHERE tenant_id = $1 AND id = $2 AND archived_at IS NULL", tenant_id, agent_id
    )
    if agent is None:
        raise NotFound("Agent not found.")
    if agent["is_orchestrator"]:
        raise BadRequest("The orchestrator routes work; it does not take handoffs.", code="orchestrator_target")
    if thread_id is not None and not await db.fetchval(
        "SELECT 1 FROM threads WHERE tenant_id = $1 AND id = $2", tenant_id, thread_id
    ):
        raise NotFound("Thread not found.")

    async with db.transaction():
        from demarly.adapters.boat_managed import ADAPTER_TYPE

        if agent["adapter_type"] == ADAPTER_TYPE:
            from . import managed_runs

            if not await managed_runs.ready_binding(tenant_id, agent_id, lock=True):
                if found := await existing():
                    return to_public(found)
                raise Conflict("The managed agent's runtime is not ready.", code="managed_runtime_not_ready")
        context = dict(context or {})
        if (
            thread_id is not None
            and not isinstance(context.get("thread_summary"), str)
            and services.available(DESK_SUMMARY)
        ):
            summary = await services.call(DESK_SUMMARY, tenant_id, thread_id)
            if summary:
                context["thread_summary"] = summary
        number = await next_number(tenant_id, "handoff")
        row = await db.fetchrow(
            """
            INSERT INTO handoffs (tenant_id, public_id, number, thread_id, agent_id, agent_name, link_id, title, brief,
                                  context, state, idempotency_key, created_by_type, created_by_id, last_event_seq)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, 'queued', $11, $12, $13, 1)
            ON CONFLICT (tenant_id, idempotency_key) WHERE idempotency_key IS NOT NULL DO NOTHING
            RETURNING *
            """,
            tenant_id,
            new_public_id("ho"),
            number,
            thread_id,
            agent_id,
            agent["name"],
            agent["link_id"],
            title,
            brief,
            context,
            idempotency_key,
            created_by_type,
            created_by_id,
        )
        if row is not None:
            await _insert_event(tenant_id, row["id"], 1, "state", {"state": QUEUED})
            if before_ticket:
                await before_ticket()
            await _thread_message(
                row,
                kind="handoff",
                body=f"Handed to {agent['name']}: {title}",
                author_type=created_by_type,
                author_id=created_by_id,
            )
            await enqueue(DISPATCH_JOB, {"handoff_id": str(row["id"])}, tenant_id=tenant_id, dedupe_key=str(row["id"]))
            await log_activity(
                tenant_id,
                actor_type=created_by_type,
                actor_id=created_by_id,
                action="handoff.created",
                entity_type="handoff",
                entity_id=row["id"],
                details={"public_id": row["public_id"], "agent_id": str(agent_id), "title": title},
            )
            await _publish_handoff(row)
    if row is None:  # lost a race on the idempotency key
        found = await existing()
        if found is None:
            raise Conflict("Could not create the handoff; try again.")
        return to_public(found)
    return to_public(row)


_WITHDRAWN_NOTE = "Withdrawn before the agent picked it up."


async def _can_withdraw_unaccepted(row: dict[str, Any]) -> bool:
    if row["accepted_at"] is not None or row["remote_id"] is not None:
        return False
    if row["state"] == QUEUED and row["dispatching_since"] is None:
        return True
    # A mailbox dispatch can only wake the agent. Push adapters may already have started a run.
    return await db.fetchval(
        "SELECT adapter_type FROM agents WHERE tenant_id = $1 AND id = $2", row["tenant_id"], row["agent_id"]
    ) == "mailbox"


async def cancel_handoff(tenant_id: UUID, handoff_id: UUID, *, requested_by: UUID | None = None) -> dict[str, Any]:
    """Stop a handoff.

    Undispatched work and unaccepted inbox items are withdrawn at once. Other work moves to
    `stop_requested` and the
    adapter is asked to stop: when the adapter confirms, the handoff becomes `cancelled`; when it
    cannot (a mailbox agent), it stays `stop_requested` with an honest note until the agent
    acknowledges or the stop window lapses. Calling this on a finished handoff returns it unchanged.
    """
    from . import dispatch  # late: dispatch imports this module

    async with db.transaction():
        current = await _require(tenant_id, handoff_id, lock=True)
        if current["state"] in TERMINAL_STATES:
            return to_public(current)
        withdrawn = current["state"] in (QUEUED, SENT, STOP_REQUESTED) and await _can_withdraw_unaccepted(current)
        if current["state"] == STOP_REQUESTED and not withdrawn:
            return to_public(current)
        reason = _WITHDRAWN_NOTE if withdrawn else "Stop requested."
        row = await transition(
            tenant_id,
            handoff_id,
            CANCELLED if withdrawn else STOP_REQUESTED,
            expected_version=current["state_version"],
            reason=reason,
            fields={"status_note": reason if withdrawn else STOP_NOTE},
        )
        if row["state"] == STOP_REQUESTED and row["remote_id"]:
            # Commit the follow-up with the stop, even if the API exits during the foreground wait.
            agent = await dispatch.load_agent(tenant_id, row["agent_id"])
            await dispatch.schedule_stop_check(tenant_id, handoff_id, row["remote_id"], agent)
    await log_activity(
        tenant_id,
        actor_type="user" if requested_by else "system",
        actor_id=requested_by,
        action="handoff.stop_requested",
        entity_type="handoff",
        entity_id=handoff_id,
        details={"public_id": row["public_id"]},
    )
    if row["state"] == CANCELLED:
        return to_public(row)

    stopped = await dispatch.stop_remote(tenant_id, row)
    message = stopped.message
    if stopped.confirmed:
        row, _ = await finalize(
            tenant_id,
            handoff_id,
            CANCELLED,
            reason=message or "The agent confirmed the stop.",
            status_note=message or "Stopped.",
        )
        return to_public(row)
    await record_unconfirmed_stop(
        tenant_id, handoff_id, message or STOP_NOTE, remote_ended=stopped.remote_ended, nudge=True
    )
    return to_public(await _require(tenant_id, handoff_id))


async def record_unconfirmed_stop(
    tenant_id: UUID, handoff_id: UUID, note: str, *, remote_ended: bool, nudge: bool = False
) -> None:
    """Only a terminal response records a stop error. A pending request has just a status note.
    Lock against the endpoint, dispatch and connector racing to report the same stop.
    """
    async with db.transaction():
        row = await _require(tenant_id, handoff_id, lock=True)
        if row["state"] != STOP_REQUESTED or row["error"] is not None:
            return
        fields = {"status_note": note}
        if remote_ended:
            fields["error"] = note
        await append_event(
            tenant_id,
            handoff_id,
            "system",
            {"text": note, "stop_confirmed": False},
            fields=fields,
            announce=True,
        )
        if remote_ended:
            await kick_agent_queue(tenant_id, row["agent_id"])
        elif nudge:
            await enqueue(NUDGE_JOB, {"handoff_id": str(handoff_id), "reason": "stop"}, tenant_id=tenant_id)


async def acknowledge_stop(tenant_id: UUID, handoff_id: UUID, *, now: datetime | None = None) -> dict[str, Any]:
    """The agent has seen the stop request. Returns the **row**."""
    row, _ = await finalize(
        tenant_id,
        handoff_id,
        CANCELLED,
        reason="The agent acknowledged the stop.",
        status_note="Stopped. The agent acknowledged.",
        now=now,
    )
    return row


async def post_handoff_note(tenant_id: UUID, handoff_id: UUID, *, kind: str, data: dict[str, Any]) -> None:
    """Add a record to a handoff's event log, e.g. an approval outcome (`kind="approval"`).

    `kind="follow_up"` with `data={"text": ...}` is a real follow-up: the agent receives it. Any
    other kind is stored as given when it is a known event kind, else as `note` with the original
    kind kept in `data.kind`.
    """
    await _require(tenant_id, handoff_id)
    if kind == "follow_up":
        await add_follow_up(tenant_id, handoff_id, text=str(data.get("text") or ""))
        return
    if kind == "state":
        raise BadRequest("State changes are not notes.")
    payload = dict(data or {})
    if kind not in EVENT_KINDS:
        payload = {**payload, "kind": kind}
        kind = "note"
    async with db.transaction():
        event = await append_event(tenant_id, handoff_id, kind, payload)
        if kind == "approval" and event is not None:
            if payload.get("status") == "approved" and payload.get("kind") == "connector_write":
                return  # Interim warning for the inbox. Only the outcome gets a Desk card and nudge.
            row = await _require(tenant_id, handoff_id)
            status = str(payload.get("status") or "updated")
            await _thread_message(row, kind="approval", body=f"Approval {status}.", data=payload)
            if row["state"] in ACTIVE_STATES:
                await enqueue(NUDGE_JOB, {"handoff_id": str(handoff_id), "reason": "approval"}, tenant_id=tenant_id)


async def read_approvals(tenant_id: UUID, handoff_id: UUID) -> list[dict[str, Any]]:
    """Return recent approval outcomes and mark those events seen for inbox notifications."""
    rows = await db.fetch(
        """
        WITH latest AS (
            SELECT DISTINCT ON (coalesce(data->>'approval_id', id::text))
                   id, handoff_id, seq, kind, data, created_at FROM handoff_events
            WHERE tenant_id = $1 AND handoff_id = $2 AND kind = 'approval'
            ORDER BY coalesce(data->>'approval_id', id::text), seq DESC
        ), recent AS (
            SELECT * FROM latest ORDER BY seq DESC LIMIT 20
        ), mark_seen AS (
            UPDATE handoffs SET last_approval_read_seq = latest.seq
            FROM (SELECT max(seq) AS seq FROM recent) latest
            WHERE tenant_id = $1 AND id = $2 AND last_approval_read_seq < latest.seq
        )
        SELECT * FROM recent ORDER BY seq
        """,
        tenant_id,
        handoff_id,
    )
    return [event_public(row) for row in rows]


# --------------------------------------------------------------------------------------------
# Questions, answers, follow-ups
# --------------------------------------------------------------------------------------------


async def ask(
    tenant_id: UUID,
    handoff_id: UUID,
    question: str,
    *,
    now: datetime | None = None,
    keep_lease: bool = False,
) -> dict[str, Any]:
    """The agent asks the user a question: the handoff waits in `needs_input`. Returns the **row**."""
    question = _clean(question, MAX_TEXT)
    if not question:
        raise BadRequest("The question is empty.")
    now = now or utcnow()
    for _ in range(8):
        row = await _require(tenant_id, handoff_id)
        state = row["state"]
        if state in TERMINAL_STATES:
            raise HandoffClosed(f"This handoff already ended ({state}).", details={"state": state})
        if state == STOP_REQUESTED:
            raise HandoffStopped("The user stopped this handoff.")
        if state in (QUEUED, SENT):
            await advance(tenant_id, handoff_id, ACCEPTED, now=now)
            continue
        question_id = new_public_id("q")
        fields = {
            "question_id": question_id,
            "question": question,
            "question_at": now,
            "answer": None,
            "answered_at": None,
            "answer_delivered_at": None,
            "answer_message_id": None,
        }
        record = {"question_id": question_id, "text": question}
        if state == NEEDS_INPUT:  # a new question replaces the unanswered one
            async with db.transaction():
                current = await db.fetchrow(
                    "SELECT state_version FROM handoffs WHERE tenant_id = $1 AND id = $2 FOR UPDATE",
                    tenant_id,
                    handoff_id,
                )
                if current is None or current["state_version"] != row["state_version"]:
                    continue
                await append_event(tenant_id, handoff_id, "question", record, fields=fields, now=now)
                row = await _require(tenant_id, handoff_id)
                await _post_question(row)
                await _publish_handoff(row)
            return row
        try:
            async with db.transaction():
                await transition(
                    tenant_id,
                    handoff_id,
                    NEEDS_INPUT,
                    expected_version=row["state_version"],
                    fields={**fields, "lease_expires_at": row["lease_expires_at"]} if keep_lease else fields,
                    event={"question_id": question_id, "question": question},
                    now=now,
                )
                await append_event(tenant_id, handoff_id, "question", record, now=now)
                return await _require(tenant_id, handoff_id)
        except StaleState:
            continue
    raise StaleState("The handoff kept changing; try again.")


async def answer_handoff(
    tenant_id: UUID,
    handoff_id: UUID,
    *,
    text: str,
    answered_by: UUID | None = None,
    message_id: UUID | None = None,
    post_to_thread: bool = True,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Store the user's answer to the open question. The agent receives it on its next
    `handoff_read` or `handoff_progress`; the handoff goes back to `working`.

    `message_id` is the thread message that carried the answer, when the user replied in the thread;
    otherwise (`post_to_thread`) the answer is also appended to the thread as a user message.
    """
    text = _clean(text, MAX_TEXT)
    if not text:
        raise BadRequest("The answer is empty.")
    now = now or utcnow()
    row = await _require(tenant_id, handoff_id)
    if row["state"] != NEEDS_INPUT or not row["question_id"]:
        raise Conflict(
            "This handoff is not waiting for an answer.", code="not_waiting", details={"state": row["state"]}
        )
    if row["lease_expires_at"] is not None and row["lease_expires_at"] <= now:
        await _expire_one(row, now)
        raise Conflict("The handoff's lease has ended.", code="not_waiting", details={"state": EXPIRED})
    messages = []
    if post_to_thread and message_id is None:
        messages.append(
            {
                "kind": "user",
                "body": text,
                "data": {"answer_to": row["question_id"]},
                "author_type": "user",
                "author_id": answered_by,
            }
        )
    async with db.transaction():
        row = await transition(
            tenant_id,
            handoff_id,
            WORKING,
            expected_version=row["state_version"],
            reason="The user answered.",
            fields={"answer": text, "answered_at": now, "answer_delivered_at": None, "answer_message_id": message_id},
            messages=messages,
            now=now,
        )
        await append_event(tenant_id, handoff_id, "answer", {"question_id": row["question_id"], "text": text}, now=now)
        await enqueue(NUDGE_JOB, {"handoff_id": str(handoff_id), "reason": "answer"}, tenant_id=tenant_id)
        return to_public(await _require(tenant_id, handoff_id))


async def add_follow_up(
    tenant_id: UUID,
    handoff_id: UUID,
    *,
    text: str,
    created_by: UUID | None = None,
    message_id: UUID | None = None,
    post_to_thread: bool = False,
) -> dict[str, Any]:
    """Queue a follow-up from the user on an open handoff. The agent sees it as a `follow_up` inbox
    item and receives the text on its next `handoff_read` or `handoff_progress`.

    Adding the same thread message twice (`message_id`) is a no-op.
    """
    text = _clean(text, MAX_TEXT)
    if not text:
        raise BadRequest("The follow-up is empty.")
    async with db.transaction():
        row = await _require(tenant_id, handoff_id, lock=True)
        if row["state"] in TERMINAL_STATES or row["state"] == STOP_REQUESTED:
            raise HandoffClosed(
                "This handoff is no longer open, so it cannot take a follow-up.", details={"state": row["state"]}
            )
        follow_up = await db.fetchrow(
            """
            INSERT INTO handoff_follow_ups (tenant_id, handoff_id, body, message_id, created_by)
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (tenant_id, message_id) WHERE message_id IS NOT NULL DO NOTHING
            RETURNING id, created_at
            """,
            tenant_id,
            handoff_id,
            text,
            message_id,
            created_by,
        )
        if follow_up is None:
            return to_public(row)
        updated = await db.fetchrow(
            """
            UPDATE handoffs
            SET follow_up_count = follow_up_count + 1, follow_ups_pending = follow_ups_pending + 1,
                last_event_seq = last_event_seq + 1
            WHERE tenant_id = $1 AND id = $2
            RETURNING *
            """,
            tenant_id,
            handoff_id,
        )
        assert updated is not None
        await _insert_event(
            tenant_id, handoff_id, updated["last_event_seq"], "follow_up", {"id": str(follow_up["id"]), "text": text}
        )
        if post_to_thread and message_id is None:
            await _thread_message(
                updated, kind="user", body=text, data={"follow_up": True}, author_type="user", author_id=created_by
            )
        await _publish_handoff(updated)
        await enqueue(NUDGE_JOB, {"handoff_id": str(handoff_id), "reason": "follow_up"}, tenant_id=tenant_id)
    return to_public(updated)


async def take_pending(
    tenant_id: UUID, handoff_id: UUID, *, now: datetime | None = None, question_id: str | None = None
) -> tuple[str | None, list[dict[str, Any]]]:
    """Hand the agent what the user sent since its last call: `(answer, follow_ups)`, each marked
    delivered. A streaming adapter passes its question ID to fetch only that active answer, even
    if another client behind the link has already read it."""
    now = now or utcnow()
    async with db.transaction():
        row = await _row(tenant_id, handoff_id, lock=True)
        if row is None:
            return None, []
        answer = row["answer"] if row["answer"] is not None and row["answer_delivered_at"] is None else None
        if question_id is not None:
            if row["state"] != WORKING or row["question_id"] != question_id:
                return None, []
            if answer is not None:
                await db.execute(
                    "UPDATE handoffs SET answer_delivered_at = $3 WHERE tenant_id = $1 AND id = $2",
                    tenant_id,
                    handoff_id,
                    now,
                )
            return row["answer"], []
        follow_ups = await db.fetch(
            """
            UPDATE handoff_follow_ups SET delivered_at = $3
            WHERE tenant_id = $1 AND handoff_id = $2 AND delivered_at IS NULL
            RETURNING id, body AS text, created_at
            """,
            tenant_id,
            handoff_id,
            now,
        )
        follow_ups.sort(key=lambda f: (f["created_at"], str(f["id"])))
        if answer is not None or follow_ups or row["follow_ups_pending"]:
            updated = await db.fetchrow(
                """
                UPDATE handoffs
                SET follow_ups_pending = 0,
                    answer_delivered_at = CASE WHEN answer IS NOT NULL THEN coalesce(answer_delivered_at, $3) END
                WHERE tenant_id = $1 AND id = $2
                RETURNING *
                """,
                tenant_id,
                handoff_id,
                now,
            )
            assert updated is not None
            await _publish_handoff(updated, tenant_wide=False)
    return answer, follow_ups


# --------------------------------------------------------------------------------------------
# Usage, late results, acknowledgement
# --------------------------------------------------------------------------------------------


async def record_usage(tenant_id: UUID, handoff_id: UUID, usage: Usage) -> None:
    """Store what the adapter learned about spend. Each report replaces the previous one (adapters
    report running totals, not increments). Missing numbers stay NULL: missing is not zero."""
    cost: Decimal | None = usage.cost_usd
    status = usage.cost_status if usage.cost_status in ("reported", "estimated", "unknown") else "unknown"
    if cost is None:
        status = "unknown"
    tokens = {
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cached_tokens": usage.cached_tokens,
        "model": usage.model,
        "provider": usage.provider,
    }
    async with db.transaction():
        row = await db.fetchrow(
            """
            UPDATE handoffs
            SET usage = $3, cost_usd = $4, cost_status = $5, last_event_seq = last_event_seq + 1
            WHERE tenant_id = $1 AND id = $2
            RETURNING *
            """,
            tenant_id,
            handoff_id,
            tokens,
            cost,
            status,
        )
        if row is None:
            return
        await _insert_event(
            tenant_id,
            handoff_id,
            row["last_event_seq"],
            "usage",
            {**tokens, "cost_usd": float(cost) if cost is not None else None, "cost_status": status},
        )
        await _publish_handoff(row, tenant_wide=False)


async def record_late_result(tenant_id: UUID, handoff_id: UUID, state: str, payload: dict[str, Any]) -> None:
    """The agent reported after the handoff had already ended. Terminal states are final, so the
    report is kept in the event log only."""
    await append_event(
        tenant_id,
        handoff_id,
        "result",
        {**payload, "late": True, "text": f"Arrived after the handoff had ended ({state}); not applied."},
    )


async def acknowledge(tenant_id: UUID, handoff_id: UUID) -> dict[str, Any]:
    """Dismiss a failed, expired or cancelled handoff from "Needs you"."""
    row = await _require(tenant_id, handoff_id)
    if row["state"] not in TERMINAL_STATES:
        raise Conflict("Only a finished handoff can be acknowledged.", code="not_finished")
    if row["acknowledged_at"] is not None:
        return to_public(row)
    async with db.transaction():
        row = await db.fetchrow(
            "UPDATE handoffs SET acknowledged_at = now() WHERE tenant_id = $1 AND id = $2 RETURNING *",
            tenant_id,
            handoff_id,
        )
        assert row is not None
        await _publish_handoff(row)
    return to_public(row)


# --------------------------------------------------------------------------------------------
# Leases
# --------------------------------------------------------------------------------------------


async def _expire_one(row: dict[str, Any], now: datetime) -> str | None:
    async with db.transaction():
        current = await _row(row["tenant_id"], row["id"], lock=True)
        if current is None or current["state_version"] != row["state_version"]:
            raise StaleState("The handoff changed in the meantime.")
        if current["state"] == STOP_REQUESTED and await _can_withdraw_unaccepted(current):
            await transition(
                current["tenant_id"],
                current["id"],
                CANCELLED,
                expected_version=current["state_version"],
                reason=_WITHDRAWN_NOTE,
                fields={"status_note": _WITHDRAWN_NOTE},
                now=now,
            )
            return "cancelled"
        deadline = current["lease_expires_at"]
        if deadline is None or deadline > now:
            return None
        return await _expire_locked(current, now)


async def _expire_locked(row: dict[str, Any], now: datetime) -> str | None:
    tenant_id, handoff_id, version = row["tenant_id"], row["id"], row["state_version"]
    agent = _agent_label(row)
    state = row["state"]
    if state == SENT:
        if row["requeue_count"] < MAX_REQUEUES:
            uncertain = row["wake_status"] == "unknown"
            note = (
                f"{agent} did not pick this up within 10 minutes. It is back in the queue and will be sent once more."
            )
            if uncertain:
                note = f"{agent} did not pick this up within 10 minutes. It remains available without another wake."
            await transition(
                tenant_id,
                handoff_id,
                QUEUED,
                expected_version=version,
                reason="Not accepted within 10 minutes; back in the queue once.",
                fields={"status_note": note},
                messages=[{"kind": "system", "body": f"{display_id(row)}: {note}", "data": {"notice": "requeued"}}],
                now=now,
            )
            await kick_agent_queue(tenant_id, row["agent_id"])
            return "requeued"
        if row["wake_status"] == "unknown":
            error = (
                f"{agent} did not accept this handoff after two 10-minute windows. The uncertain send was not repeated."
            )
        else:
            error = f"{agent} did not accept this handoff. It was sent twice and waited 10 minutes each time."
        await transition(
            tenant_id,
            handoff_id,
            EXPIRED,
            expected_version=version,
            reason="Not accepted in time.",
            fields={"error": error, "status_note": None},
            event={"error": error},
            now=now,
        )
        return "expired"
    if state in (ACCEPTED, WORKING, NEEDS_INPUT):
        capped = row["lease_cap_at"] is not None and row["lease_cap_at"] <= now
        error = (
            f"{agent} held this handoff for 24 hours without finishing it."
            if capped
            else f"{agent} stopped reporting progress, so its 2-hour lease ran out."
        )
        await transition(
            tenant_id,
            handoff_id,
            EXPIRED,
            expected_version=version,
            reason="The lease ran out.",
            fields={"error": error, "status_note": None},
            event={"error": error},
            now=now,
        )
        return "expired"
    if state == STOP_REQUESTED:
        note = row["error"] or "Stopped. The agent did not acknowledge, so it may still be working in its own app."
        await transition(
            tenant_id,
            handoff_id,
            CANCELLED,
            expected_version=version,
            reason=row["error"] or "The agent did not acknowledge the stop.",
            fields={"status_note": note},
            now=now,
        )
        return "cancelled"
    return None


async def sweep_leases(now: datetime | None = None) -> dict[str, int]:
    """Enforce the leases across all tenants. Safe to run from several processes and after a
    restart: everything it needs is in the rows, and every change is a compare-and-set."""
    now = now or utcnow()
    counts = {"requeued": 0, "expired": 0, "cancelled": 0, "failed": 0}
    rows = await db.fetch(
        """
        SELECT h.* FROM handoffs h
        WHERE (h.state IN ('sent', 'accepted', 'working', 'needs_input', 'stop_requested') AND h.lease_expires_at <= $1)
           OR (h.state = 'stop_requested' AND h.accepted_at IS NULL AND h.remote_id IS NULL
               AND EXISTS (
                   SELECT 1 FROM agents a
                   WHERE a.tenant_id = h.tenant_id AND a.id = h.agent_id AND a.adapter_type = 'mailbox'
               ))
        ORDER BY h.lease_expires_at
        LIMIT 500
        """,
        now,
    )
    for row in rows:
        try:
            outcome = await _expire_one(row, now)
        except (StaleState, IllegalTransition):
            continue  # it moved while we looked: the agent accepted, finished or was stopped
        except Exception:
            logger.exception("lease sweep failed for handoff %s", row["id"])
            continue
        if outcome:
            counts[outcome] += 1

    # Open handoffs whose agent was deleted can never be finished by anyone.
    orphans = await db.fetch(
        """
        SELECT * FROM handoffs
        WHERE agent_id IS NULL AND state IN ('queued', 'sent', 'accepted', 'working', 'needs_input', 'stop_requested')
        LIMIT 500
        """
    )
    for row in orphans:
        try:
            if row["state"] == STOP_REQUESTED:
                _, changed = await finalize(
                    row["tenant_id"], row["id"], CANCELLED, reason="The agent was removed.", now=now
                )
            else:
                _, changed = await finalize(
                    row["tenant_id"],
                    row["id"],
                    FAILED,
                    error="The agent was removed before it finished this handoff.",
                    reason="The agent was removed.",
                    now=now,
                )
        except Exception:
            logger.exception("could not close orphaned handoff %s", row["id"])
            continue
        if changed:
            counts["failed"] += 1
    return counts
