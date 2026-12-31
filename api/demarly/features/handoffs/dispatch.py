"""Sending queued handoffs through an adapter.

A `handoffs.dispatch` job is a trigger for one agent's queue. While the agent has a free slot it:

1. **Claims** the oldest waiting handoff. Under a per-agent advisory lock the job checks that the
   agent can take work (not paused, link usable, not offline without a way to wake it, a free
   slot), then marks the row (`dispatching_since`, `dispatching_by` = the job id). A handoff that
   cannot go stays `queued` with a `status_note` saying why.
2. **Dispatches** it: `adapter.dispatch(ctx)` runs once. Its `on_event` calls become
   `handoff_events`; a `state` event from the adapter moves the handoff (`sent`, `accepted`,
   `working`, `needs_input`); `on_usage` records spend.
3. **Applies the result**: `sent` leaves the handoff with the agent, `done` / `failed` /
   `cancelled` end it.

An uncertain send is never replayed. A job that finds a claim of its own from an earlier run (the
process died mid-send) marks that handoff `sent` with an honest note and does not call the adapter
again; the sweep does the same for a claim whose job is gone. The only retry is for a failure the
adapter declares certain to have reached nobody (`retryable=True`), up to `MAX_DISPATCH_ATTEMPTS`,
paced by the sweep.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from contextlib import nullcontext
from datetime import datetime
from typing import Any
from uuid import UUID

from demarly import db, events
from demarly import secrets as secret_store
from demarly.adapters import runs_http
from demarly.adapters.base import (
    AgentAdapter,
    DispatchContext,
    DispatchResult,
    StopContext,
    StopResult,
    UnknownAdapterError,
    Usage,
    get_adapter,
)
from demarly.adapters.boat_managed import ADAPTER_TYPE as MANAGED_ADAPTER_TYPE
from demarly.events import handoff_topic
from demarly.features.agent_computer import service as computer
from demarly.features.dots import service as dot_events
from demarly.jobs import enqueue

from . import managed_runs, service
from .states import (
    ACCEPTED,
    ACTIVE_STATES,
    ADAPTER_EVENT_KINDS,
    CANCELLED,
    DEFAULT_MAX_ACTIVE,
    DISPATCH_STALE_AFTER,
    DONE,
    EXPIRED,
    FAILED,
    MAX_DISPATCH_ATTEMPTS,
    QUEUED,
    SENT,
    STOP_REQUESTED,
    TERMINAL_STATES,
    WORKING,
)

logger = logging.getLogger("demarly.handoffs.dispatch")

UNCERTAIN_NOTE = (
    "The send was interrupted, so it is not known whether it reached the agent. It is not sent again automatically."
)


# --------------------------------------------------------------------------------------------
# Loading what a dispatch needs
# --------------------------------------------------------------------------------------------


async def load_agent(tenant_id: UUID, agent_id: UUID | None) -> dict[str, Any] | None:
    if agent_id is None:
        return None
    return await db.fetchrow("SELECT * FROM agents WHERE tenant_id = $1 AND id = $2", tenant_id, agent_id)


async def load_link(tenant_id: UUID, link_id: UUID | None) -> dict[str, Any] | None:
    if link_id is None:
        return None
    return await db.fetchrow("SELECT * FROM agent_links WHERE tenant_id = $1 AND id = $2", tenant_id, link_id)


def max_active(agent: dict[str, Any]) -> int:
    """How many handoffs this agent works on at once: `adapter_config.max_active_handoffs`, default 1."""
    if agent.get("adapter_type") == MANAGED_ADAPTER_TYPE:
        return 1
    raw = (agent.get("adapter_config") or {}).get("max_active_handoffs")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_MAX_ACTIVE
    return max(1, min(value, 50))


def can_wake(adapter: AgentAdapter, agent: dict[str, Any], link: dict[str, Any] | None) -> bool:
    """Whether Demarly can reach this particular agent. An adapter may refine its static capability
    with `capabilities_for(agent, link)` (the mailbox adapter can wake only when the link has a URL)."""
    refine = getattr(adapter, "capabilities_for", None)
    capabilities = refine(agent, link) if callable(refine) else adapter.capabilities
    return bool(capabilities.can_wake)


async def gate_note(
    agent: dict[str, Any], link: dict[str, Any] | None, adapter: AgentAdapter, *, ignore_offline: bool = False
) -> str | None:
    """Why this agent cannot be sent work right now, as a sentence for the user. None = it can."""
    name = agent["name"]
    if agent["paused_at"] is not None or agent["status"] == "paused":
        return f"{name} is paused. This handoff will be sent when it is resumed."
    if link is not None and link["status"] in ("disabled", "revoked"):
        return f"The link for {name} is {link['status']}. This handoff will be sent when the link is active again."
    if link is None and getattr(adapter, "requires_link", False):
        return f"{name} is not connected through a link yet. This handoff will be sent once it is."
    if adapter.type == MANAGED_ADAPTER_TYPE:
        if not await managed_runs.ready_binding(agent["tenant_id"], agent["id"]):
            return f"{name}'s managed runtime is unavailable. This handoff will wait for it to become ready."
        if await managed_runs.has_settling_run(agent["tenant_id"], agent["id"]):
            return f"Waiting for {name}'s managed runtime to finish its previous handoff."
        if await computer.user_holds_control(agent["tenant_id"], agent["id"]):
            return _control_note(agent)
    if (
        not ignore_offline
        and agent["status"] == "offline"
        and not can_wake(adapter, agent, link)
        and (adapter.type != "mailbox" or not await dot_events.can_wake(agent["tenant_id"], agent["id"], link))
    ):
        if link and adapter.type == "mailbox" and link["kind"] == "grok":
            from demarly.features.agents.delivery import routine_for_link

            if await routine_for_link(agent["tenant_id"], link["id"]):
                return None
        return f"{name} is offline. It will receive this handoff the next time it checks its inbox."
    return None


async def _waiting(tenant_id: UUID, agent_id: UUID) -> list[dict[str, Any]]:
    """Queued handoffs nobody is dispatching, oldest first."""
    return await db.fetch(
        """
        SELECT * FROM handoffs
        WHERE tenant_id = $1 AND agent_id = $2 AND state = 'queued' AND dispatching_since IS NULL
        ORDER BY created_at, number
        """,
        tenant_id,
        agent_id,
    )


async def _occupying(tenant_id: UUID, agent: dict[str, Any]) -> list[dict[str, Any]]:
    """A pending HTTP stop holds its slot until a remote outcome or the stop deadline.
    The VPS connector enforces this separately when it polls for the next job.
    """
    return await db.fetch(
        """
        SELECT * FROM handoffs
        WHERE tenant_id = $1 AND agent_id = $2
          AND (state = ANY($3::text[]) OR (state = 'queued' AND dispatching_since IS NOT NULL)
               OR ($4::boolean AND state = 'stop_requested' AND error IS NULL))
        ORDER BY created_at, number
        """,
        tenant_id,
        agent["id"],
        sorted(ACTIVE_STATES),
        agent["adapter_type"] == "runs_http",
    )


async def _set_notes(rows: list[dict[str, Any]], note: str | None) -> None:
    """Tell the user why these handoffs are waiting. Only rows whose note changes are touched."""
    for row in rows:
        if row["status_note"] == note:
            continue
        updated = await db.fetchrow(
            """
            UPDATE handoffs SET status_note = $3
            WHERE tenant_id = $1 AND id = $2 AND state = 'queued' AND dispatching_since IS NULL
            RETURNING *
            """,
            row["tenant_id"],
            row["id"],
            note,
        )
        if updated is not None:
            await service._publish_handoff(updated)


def _control_note(agent: dict[str, Any]) -> str:
    return (
        f"Waiting: someone has control of {agent['name']}'s computer. "
        "This handoff will start when they hand control back or it expires."
    )


def _busy_note(agent: dict[str, Any], holder: dict[str, Any]) -> str:
    return f"Waiting for {agent['name']} to finish {service.display_id(holder)}."


async def claim(
    tenant_id: UUID,
    agent: dict[str, Any],
    link: dict[str, Any] | None,
    adapter: AgentAdapter,
    *,
    claimed_by: UUID | None = None,
    ignore_offline: bool = False,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Claim the oldest waiting handoff of this agent for one dispatch attempt and return its row.

    Always the oldest, so the queue is first in, first out whichever job gets here first. Returns
    None when nothing may go now; the waiting handoffs then carry a `status_note` saying why.
    `claimed_by` is the id of the job doing the dispatch: it is how a later run tells its own
    interrupted attempt from another job's attempt that is still in flight.
    """
    now = now or service.utcnow()
    async with db.transaction():
        await db.advisory_xact_lock(f"handoffs.dispatch:{agent['id']}")
        waiting = await _waiting(tenant_id, agent["id"])
        if ignore_offline:
            from demarly.features.agents.delivery import TEST_PREFIX

            waiting = [row for row in waiting if not (row["idempotency_key"] or "").startswith(TEST_PREFIX)]
        if not waiting:
            return None
        note = await gate_note(agent, link, adapter, ignore_offline=ignore_offline)
        binding = None
        if note is None and adapter.type == MANAGED_ADAPTER_TYPE:
            binding = await managed_runs.ready_binding(tenant_id, agent["id"], lock=True)
            if binding is None:
                note = f"{agent['name']}'s managed runtime is unavailable."
            elif await managed_runs.has_settling_run(tenant_id, agent["id"]):
                note = f"Waiting for {agent['name']}'s managed runtime to finish its previous handoff."
            elif await computer.lock_user_control(tenant_id, agent["id"]):
                # Holds the computer row lock until this claim commits: take_control cannot slip in
                # between this check and the reserved run it will then see.
                note = _control_note(agent)
        occupying: list[dict[str, Any]] = []
        if note is None:
            occupying = await _occupying(tenant_id, agent)
            if len(occupying) >= max_active(agent):
                note = _busy_note(agent, occupying[0])
        if note is not None:
            await _set_notes(waiting, note)
            return None
        head = waiting[0]
        claimed = await db.fetchrow(
            """
            UPDATE handoffs
            SET dispatching_since = $4, dispatching_by = $5, dispatch_attempts = dispatch_attempts + 1,
                status_note = NULL
            WHERE tenant_id = $1 AND id = $2 AND state = 'queued' AND state_version = $3 AND dispatching_since IS NULL
            RETURNING *
            """,
            tenant_id,
            head["id"],
            head["state_version"],
            now,
            claimed_by,
        )
        if claimed is None:
            return None
        if binding is not None:
            await managed_runs.reserve(claimed, binding)
        if len(occupying) + 1 >= max_active(agent):
            await _set_notes(waiting[1:], _busy_note(agent, claimed))
        return claimed


async def pull(tenant_id: UUID, agent: dict[str, Any], link: dict[str, Any] | None) -> dict[str, Any] | None:
    """The agent is checking its inbox: give it the next waiting handoff without a wake.

    This is how a mailbox agent that cannot be woken gets its work: the handoff waited in `queued`
    while the agent was away and becomes `sent` the moment the agent looks. Returns the row.
    """
    if agent["adapter_type"] != "mailbox":
        return None
    try:
        adapter = get_adapter("mailbox")
    except UnknownAdapterError:
        return None
    claimed = await claim(tenant_id, agent, link, adapter, ignore_offline=True)
    if claimed is None:
        return None
    return await service.advance(
        tenant_id,
        claimed["id"],
        SENT,
        reason="Picked up when the agent checked its inbox.",
        fields={"wake_status": "unknown" if claimed["wake_status"] == "unknown" else "none"},
    )


# --------------------------------------------------------------------------------------------
# One dispatch attempt
# --------------------------------------------------------------------------------------------


async def _session_id(tenant_id: UUID, agent_id: UUID, thread_id: UUID | None) -> str | None:
    return await db.fetchval(
        """
        SELECT session_id FROM agent_sessions
        WHERE tenant_id = $1 AND agent_id = $2 AND thread_id IS NOT DISTINCT FROM $3
        """,
        tenant_id,
        agent_id,
        thread_id,
    )


async def save_session(
    tenant_id: UUID, agent_id: UUID, thread_id: UUID | None, session_id: str, adapter_type: str
) -> None:
    """Remember the remote session for this agent and thread; the next dispatch passes it back."""
    await db.execute(
        """
        INSERT INTO agent_sessions (tenant_id, agent_id, thread_id, session_id, adapter_type)
        VALUES ($1, $2, $3, $4, $5)
        ON CONFLICT ON CONSTRAINT agent_sessions_unique
        DO UPDATE SET session_id = EXCLUDED.session_id, adapter_type = EXCLUDED.adapter_type, last_used_at = now()
        """,
        tenant_id,
        agent_id,
        thread_id,
        session_id,
        adapter_type,
    )


async def _watch_for_stop(tenant_id: UUID, handoff_id: UUID, cancel: asyncio.Event) -> None:
    """Set the adapter's cancel signal when the user stops the handoff, from any API process."""
    if not events.hub_running():
        return
    stopped = (STOP_REQUESTED, CANCELLED, EXPIRED)

    async def state() -> str | None:
        return await db.fetchval("SELECT state FROM handoffs WHERE tenant_id = $1 AND id = $2", tenant_id, handoff_id)

    async with events.subscription(tenant_id, [handoff_topic(handoff_id)]) as sub:
        if await state() in stopped:
            cancel.set()
            return
        async for event in sub:
            if event.control:
                if await state() in stopped:
                    cancel.set()
                    return
            elif event.event == "handoff" and (event.payload.get("handoff") or {}).get("state") in stopped:
                cancel.set()
                return


async def _adapter_state(tenant_id: UUID, handoff_id: UUID, data: dict[str, Any], *, keep_lease: bool) -> str | None:
    """A lifecycle signal from the adapter. It can only move the handoff forward."""
    target = data.get("state")
    reason = data.get("reason")
    if target in (SENT, ACCEPTED, WORKING):
        remote_id = data.get("remote_id")
        await service.advance(
            tenant_id,
            handoff_id,
            target,
            reason=str(reason) if reason else None,
            fields={"remote_id": remote_id} if target == SENT and isinstance(remote_id, str) else None,
        )
    elif target == "needs_input":
        question = str(data.get("question") or data.get("text") or "").strip()
        if question:
            try:
                row = await service.ask(tenant_id, handoff_id, question, keep_lease=keep_lease)
                return row["question_id"]
            except (service.HandoffClosed, service.HandoffStopped):
                pass
    else:
        logger.warning("adapter sent an unsupported state event for handoff %s: %r", handoff_id, target)
    return None


async def _wait_for_answer(tenant_id: UUID, handoff_id: UUID, question_id: str, cancel: asyncio.Event) -> str | None:
    # Subscribe before checking storage so an answer committed before or during setup is seen.
    listen = events.subscription(tenant_id, [handoff_topic(handoff_id)]) if events.hub_running() else nullcontext()
    async with listen as sub:
        while not cancel.is_set():
            row = await service._row(tenant_id, handoff_id)
            if row is None or row["state"] in TERMINAL_STATES or row["state"] == STOP_REQUESTED:
                cancel.set()
                return None
            if row["question_id"] != question_id:
                return None
            now = service.utcnow()
            lease = row["lease_expires_at"]
            if lease is not None and lease <= now:
                try:
                    await service._expire_one(row, now)
                except service.StaleState:
                    pass
                continue
            if row["state"] == WORKING and row["answer"] is not None:
                answer, _ = await service.take_pending(tenant_id, handoff_id, question_id=question_id)
                if answer is not None:
                    return answer
                continue  # the state or question changed while we acquired the row lock
            # NOTIFY is a wakeup. Poll storage too, including after a listener reconnect.
            delay = min(1.0, (lease - now).total_seconds()) if lease is not None else 1.0
            if sub is None:
                await asyncio.sleep(delay)
                continue
            try:
                await sub.get(timeout=delay)
            except TimeoutError:
                pass
            except events.SubscriptionClosed:
                return None
    return None


def _normalize(kind: str, data: Any) -> tuple[str, dict[str, Any]]:
    payload = dict(data) if isinstance(data, dict) else {"value": data}
    if kind == "question":
        # The adapter's raw frame is diagnostic. The needs_input signal creates the answerable question.
        return "system", {**payload, "kind": "question"}
    if kind in ADAPTER_EVENT_KINDS:
        return kind, payload
    return "system", {**payload, "kind": kind}


def _result_payload(output: dict[str, Any] | None) -> dict[str, Any]:
    payload = dict(output or {})
    if "summary" not in payload:
        payload["summary"] = str(payload.get("text") or "")
    payload.setdefault("citations", [])
    return payload


async def _cancel_unsent(row: dict[str, Any]) -> None:
    if row["sent_at"] is not None or row["remote_id"] is not None:
        return  # This attempt was unsent, but a previous one may still be live.
    note = "Stopped before the agent accepted the run."
    await service.finalize(row["tenant_id"], row["id"], CANCELLED, reason=note, status_note=note)


async def _apply_result(
    tenant_id: UUID, handoff: dict[str, Any], agent: dict[str, Any], adapter: AgentAdapter, result: DispatchResult
) -> bool:
    """Returns False when the handoff was released for a later retry (the caller then stops)."""
    handoff_id = handoff["id"]
    if result.usage is not None:
        await service.record_usage(tenant_id, handoff_id, result.usage)
    if result.session_id:
        await save_session(tenant_id, agent["id"], handoff["thread_id"], result.session_id, adapter.type)

    if result.outcome == "sent":
        output = result.output or {}
        wake = output.get("wake")
        if wake not in ("delivered", "rejected", "unknown", "none"):
            wake = {True: "delivered", False: "rejected"}.get(result.delivered, "unknown")
        await service.advance(tenant_id, handoff_id, SENT)
        text = (
            str(output.get("detail") or "")
            or {
                "delivered": "The agent was woken.",
                "rejected": "The wake was rejected. The agent will see this handoff when it next checks its inbox.",
                "unknown": "The wake could not be confirmed. It is not sent again automatically.",
                "none": "No wake is configured. The agent will see this handoff when it next checks its inbox.",
            }[wake]
        )
        fields: dict[str, Any] = {"wake_status": wake}
        if result.remote_id:
            fields["remote_id"] = result.remote_id
        await service.append_event(
            tenant_id,
            handoff_id,
            "system",
            {"text": text, "wake": wake, **({"http_status": output["http_status"]} if "http_status" in output else {})},
            fields=fields,
            announce=True,
        )
        return True

    if result.remote_id:
        await db.execute(
            "UPDATE handoffs SET remote_id = $3 WHERE tenant_id = $1 AND id = $2",
            tenant_id,
            handoff_id,
            result.remote_id,
        )
    if result.outcome == "done":
        row, _ = await service.finalize(tenant_id, handoff_id, DONE, result=_result_payload(result.output))
        if adapter.type == "runs_http" and row["state"] == STOP_REQUESTED:
            await service.record_unconfirmed_stop(
                tenant_id, handoff_id, "The run completed, so the stop did not cancel it.", remote_ended=True
            )
        return True
    if result.outcome == "cancelled":
        row, _ = await service.finalize(
            tenant_id,
            handoff_id,
            FAILED,
            error=result.error or f"{agent['name']} cancelled the run on its side.",
            reason="Cancelled by the agent.",
        )
        if row["state"] == STOP_REQUESTED:
            if result.error_code == "stop_unconfirmed":
                note = result.error or "The remote agent did not confirm the stop."
                await service.record_unconfirmed_stop(tenant_id, handoff_id, note, remote_ended=result.remote_ended)
            elif adapter.type == "runs_http" and result.delivered is False:
                await _cancel_unsent(row)
            else:
                await service.finalize(
                    tenant_id, handoff_id, CANCELLED, reason="The agent confirmed the stop.", status_note="Stopped."
                )
        return True

    # failed
    error = result.error or f"{agent['name']} could not take this handoff."
    if result.retryable and handoff["dispatch_attempts"] < MAX_DISPATCH_ATTEMPTS:
        # Certain that nothing reached the agent: release the claim; the sweep sends it again.
        note = f"Could not reach {agent['name']}: {error} Trying again shortly."
        async with db.transaction():
            released = await db.fetchrow(
                """
                UPDATE handoffs SET dispatching_since = NULL, dispatching_by = NULL, status_note = $3
                WHERE tenant_id = $1 AND id = $2 AND state = 'queued'
                RETURNING *
                """,
                tenant_id,
                handoff_id,
                note,
            )
            if released is not None:
                await service._publish_handoff(released)
        if released is not None:
            await service.append_event(tenant_id, handoff_id, "system", {"text": note, "error_code": result.error_code})
            return False
        # Stop may have won the race with the retry UPDATE.
        row = await service._require(tenant_id, handoff_id)
    else:
        row, _ = await service.finalize(tenant_id, handoff_id, FAILED, error=error, reason=result.error_code)
    if adapter.type == "runs_http" and row["state"] == STOP_REQUESTED:
        if result.retryable or result.delivered is False:
            await _cancel_unsent(row)
        elif result.remote_ended:
            note = "The run failed, so the stop did not cancel it." if result.error_code == "remote_failed" else error
            await service.record_unconfirmed_stop(tenant_id, handoff_id, note, remote_ended=True)
    return True


async def run_adapter(
    tenant_id: UUID,
    handoff: dict[str, Any],
    agent: dict[str, Any],
    link: dict[str, Any] | None,
    adapter: AgentAdapter,
) -> bool:
    """Run one claimed dispatch attempt to its outcome. Returns False when the handoff was put back
    for a later retry, in which case the caller must not claim again right away."""
    handoff_id = handoff["id"]
    cancel = asyncio.Event()
    question_id: str | None = None
    submitted_id: str | None = None
    current = await service._require(tenant_id, handoff_id)
    if current["state"] != QUEUED:
        if adapter.type == "runs_http" and current["state"] == STOP_REQUESTED:
            await _cancel_unsent(current)
        return True

    async def on_event(kind: str, data: dict[str, Any]) -> None:
        nonlocal question_id, submitted_id
        if kind == "state":
            if isinstance(data, dict) and data.get("state") == SENT:
                submitted_id = data.get("remote_id")
            opened = await _adapter_state(
                tenant_id,
                handoff_id,
                data if isinstance(data, dict) else {},
                keep_lease=adapter.capabilities.can_stream,
            )
            if opened is not None:
                question_id = opened
            return
        kind, payload = _normalize(kind, data)
        await service.append_event(tenant_id, handoff_id, kind, payload, renew_lease=True)

    async def on_usage(usage: Usage) -> None:
        await service.record_usage(tenant_id, handoff_id, usage)

    async def answer_question(question: str, *, gate: str, request_id: str | None) -> str | None:
        nonlocal question_id
        current, question_id = question_id, None
        if current is None:
            return None
        return await _wait_for_answer(tenant_id, handoff_id, current, cancel)

    async def stop_in_progress() -> bool | None:
        async with db.transaction():
            row = await service._require(tenant_id, handoff_id, lock=True)
            if row["state"] != STOP_REQUESTED:
                return None if row["state"] == CANCELLED else False
            if row["error"] is not None or row["lease_expires_at"] <= service.utcnow():
                return None
            if row["remote_id"] is not None:
                return True if row["remote_id"] == submitted_id else None
            if submitted_id:
                # Stop won the race with submission. Save the run and its follow-up before
                # dispatch sends the stop, so a restart during its wait cannot strand the slot.
                await db.execute(
                    "UPDATE handoffs SET remote_id = $3 WHERE tenant_id = $1 AND id = $2",
                    tenant_id,
                    handoff_id,
                    submitted_id,
                )
                await schedule_stop_check(tenant_id, handoff_id, submitted_id, agent)
            return False

    ctx = DispatchContext(
        tenant_id=tenant_id,
        stop_in_progress=stop_in_progress,
        handoff=handoff,
        agent=agent,
        link=link,
        config=dict(agent["adapter_config"] or {}),
        secrets=await secret_store.get_secrets(tenant_id, f"agent/{agent['id']}/"),
        session_id=await _session_id(tenant_id, agent["id"], handoff["thread_id"]),
        on_event=on_event,
        on_usage=on_usage,
        cancel=cancel,
        attempt=handoff["dispatch_attempts"],
        answer_question=answer_question if adapter.capabilities.can_stream else None,
    )
    watcher = asyncio.create_task(_watch_for_stop(tenant_id, handoff_id, cancel), name="demarly-handoff-stop-watch")
    try:
        result = await adapter.dispatch(ctx)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.exception("adapter %s raised while dispatching handoff %s", adapter.type, handoff_id)
        await service.finalize(
            tenant_id,
            handoff_id,
            FAILED,
            error=(
                f"The {adapter.type} adapter stopped unexpectedly ({type(exc).__name__}). "
                "It is not known whether the agent received this handoff."
            ),
            reason="adapter_error",
        )
        return True
    finally:
        watcher.cancel()
        try:
            await watcher
        except (asyncio.CancelledError, Exception):
            pass
    return await _apply_result(tenant_id, handoff, agent, adapter, result)


async def mark_uncertain(tenant_id: UUID, handoff: dict[str, Any]) -> None:
    """A previous attempt claimed this handoff and never finished. Do not send again."""
    await service.advance(tenant_id, handoff["id"], SENT, reason=UNCERTAIN_NOTE, fields={"wake_status": "unknown"})
    await service.append_event(tenant_id, handoff["id"], "system", {"text": UNCERTAIN_NOTE, "wake": "unknown"})


async def run_dispatch(tenant_id: UUID, handoff_id: UUID, *, job_id: UUID | None = None) -> None:
    """Body of the `handoffs.dispatch` job: send what the agent of this handoff can take now."""
    if job_id is not None:
        # Claims this very job made in an earlier run that never finished: interrupted sends.
        interrupted = await db.fetch(
            """
            SELECT h.* FROM handoffs h
            WHERE h.tenant_id = $1 AND h.state = 'queued' AND h.dispatching_by = $2
              AND NOT EXISTS (SELECT 1 FROM managed_agent_runs r
                  WHERE r.tenant_id = h.tenant_id AND r.handoff_id = h.id AND r.finished_at IS NULL)
            """,
            tenant_id,
            job_id,
        )
        for row in interrupted:
            await mark_uncertain(tenant_id, row)
    handoff = await service._row(tenant_id, handoff_id)
    if handoff is None or handoff["state"] != QUEUED:
        return
    agent = await load_agent(tenant_id, handoff["agent_id"])
    if agent is None:
        await service.finalize(
            tenant_id, handoff_id, FAILED, error="The agent was removed before this handoff could be sent."
        )
        return
    try:
        adapter = get_adapter(agent["adapter_type"])
    except UnknownAdapterError:
        if handoff["dispatching_since"] is None:
            await service.finalize(
                tenant_id,
                handoff_id,
                FAILED,
                error=(
                    f"{agent['name']} uses the {agent['adapter_type']} adapter, which is not installed in this "
                    "build. The handoff was not sent."
                ),
                reason="adapter_not_installed",
            )
        return
    link = await load_link(tenant_id, agent["link_id"])
    for _ in range(max_active(agent)):
        claimed = await claim(tenant_id, agent, link, adapter, claimed_by=job_id)
        if claimed is None:
            return
        if adapter.type == MANAGED_ADAPTER_TYPE:
            return  # The claim transaction also enqueued the durable managed run.
        if claimed["requeue_count"] and claimed["wake_status"] == "unknown":
            await service.advance(
                tenant_id, claimed["id"], SENT, reason="The inbox remains open. The uncertain send was not repeated."
            )
            continue
        if not await run_adapter(tenant_id, claimed, agent, link, adapter):
            return


# --------------------------------------------------------------------------------------------
# Stop and nudge
# --------------------------------------------------------------------------------------------


async def _remote_context(tenant_id: UUID, handoff: dict[str, Any]) -> tuple[AgentAdapter, StopContext] | None:
    agent = await load_agent(tenant_id, handoff["agent_id"])
    if agent is None:
        return None
    try:
        adapter = get_adapter(agent["adapter_type"])
    except UnknownAdapterError:
        return None
    link = await load_link(tenant_id, agent["link_id"])
    return adapter, StopContext(
        tenant_id=tenant_id,
        handoff=handoff,
        agent=agent,
        link=link,
        config=dict(agent["adapter_config"] or {}),
        secrets=await secret_store.get_secrets(tenant_id, f"agent/{agent['id']}/"),
        session_id=await _session_id(tenant_id, agent["id"], handoff["thread_id"]),
        remote_id=handoff["remote_id"],
    )


STOP_CHECK_JOB = "handoffs.check_http_stop"


async def _pending_http_stop(tenant_id: UUID, handoff_id: UUID, *, lock: bool = False) -> dict[str, Any] | None:
    sql = """
        SELECT h.remote_id, h.lease_expires_at, a.id, a.link_id, a.adapter_config
        FROM handoffs h JOIN agents a ON a.tenant_id = h.tenant_id AND a.id = h.agent_id
        LEFT JOIN agent_links l ON l.tenant_id = h.tenant_id AND l.id = h.link_id
        WHERE h.tenant_id = $1 AND h.id = $2 AND h.state = 'stop_requested'
          AND h.error IS NULL AND h.remote_id IS NOT NULL AND h.lease_expires_at > clock_timestamp()
          AND a.adapter_type = 'runs_http' AND a.archived_at IS NULL AND a.link_id IS NOT DISTINCT FROM h.link_id
          AND (h.link_id IS NULL OR l.status NOT IN ('disabled', 'revoked'))
    """
    return await db.fetchrow(sql + (" FOR UPDATE OF h, a" if lock else ""), tenant_id, handoff_id)


def _stop_scope(remote_id: str, agent: dict[str, Any]) -> str:
    # Bind the check to this run and gateway without copying connection details into the job.
    config = agent["adapter_config"]
    target = [str(agent["id"]), str(agent["link_id"]), remote_id, config.get("base_url") or config.get("url")]
    return hashlib.sha256(json.dumps(target).encode()).hexdigest()


async def schedule_stop_check(tenant_id: UUID, handoff_id: UUID, remote_id: str, agent: dict[str, Any] | None) -> None:
    if not agent or agent["adapter_type"] != "runs_http":
        return
    await enqueue(
        STOP_CHECK_JOB,
        {"handoff_id": str(handoff_id), "scope": _stop_scope(remote_id, agent)},
        tenant_id=tenant_id,
        dedupe_key=str(handoff_id),
        delay=runs_http.STOP_WAIT_SECONDS + 2,
    )


async def check_http_stop(tenant_id: UUID, handoff_id: UUID, scope: str) -> bool:
    """Return False only while the same stop still needs another status check."""
    row = await _pending_http_stop(tenant_id, handoff_id)
    if not row or _stop_scope(row["remote_id"], row) != scope:
        return True
    secrets = await secret_store.get_secrets(tenant_id, f"agent/{row['id']}/")
    remaining = (row["lease_expires_at"] - service.utcnow()).total_seconds()
    if remaining <= 0:
        return True
    try:
        async with asyncio.timeout(remaining):
            result = await runs_http.read_stop_status(row["adapter_config"], secrets, row["remote_id"])
    except TimeoutError:
        return True
    if not result.remote_ended:
        return False

    # No lock during HTTP. A sweep, dispatch, or a change of gateway can supersede this result.
    async with db.transaction():
        current = await _pending_http_stop(tenant_id, handoff_id, lock=True)
        if not current or _stop_scope(current["remote_id"], current) != scope:
            return True
        if current["lease_expires_at"] <= service.utcnow():
            return True
        if result.confirmed:
            await service.finalize(tenant_id, handoff_id, CANCELLED, reason=result.message, status_note=result.message)
        else:
            await service.record_unconfirmed_stop(tenant_id, handoff_id, result.message, remote_ended=True)
    return True


async def stop_remote(tenant_id: UUID, handoff: dict[str, Any]) -> StopResult:
    """Ask the adapter to stop the remote work."""
    remote = await _remote_context(tenant_id, handoff)
    if remote is None:
        return StopResult(False)
    adapter, ctx = remote
    try:
        return await adapter.stop(ctx)
    except Exception:
        logger.exception("adapter %s raised while stopping handoff %s", adapter.type, handoff["id"])
        return StopResult(False)


async def nudge(tenant_id: UUID, handoff_id: UUID, reason: str) -> None:
    """Tell the agent something new is waiting on an open handoff (`answer`, `follow_up`, `stop`).

    Adapters opt in with `async def nudge(self, ctx: StopContext, reason: str) -> None`; the mailbox
    adapter sends one wake. Best effort, one attempt.
    """
    handoff = await service._row(tenant_id, handoff_id)
    if handoff is None or handoff["state"] in TERMINAL_STATES or handoff["state"] == QUEUED:
        return
    remote = await _remote_context(tenant_id, handoff)
    if remote is None:
        return
    adapter, ctx = remote
    hook = getattr(adapter, "nudge", None)
    if not callable(hook):
        return
    try:
        await hook(ctx, reason)
    except Exception:
        logger.exception("adapter %s raised while nudging handoff %s", adapter.type, handoff_id)


# --------------------------------------------------------------------------------------------
# Sweep
# --------------------------------------------------------------------------------------------


async def sweep_queues(now: datetime | None = None) -> dict[str, int]:
    """Recover interrupted sends and start queued handoffs whose agent can take them now (resumed,
    reconnected, slot free). Handoffs that still cannot go get their `status_note` refreshed."""
    now = now or service.utcnow()
    counts = {"uncertain": 0, "kicked": 0}

    stale = await db.fetch(
        """
        SELECT h.* FROM handoffs h
        WHERE h.state = 'queued' AND h.dispatching_since IS NOT NULL AND h.dispatching_since <= $1
          AND NOT EXISTS (SELECT 1 FROM managed_agent_runs r
              WHERE r.tenant_id = h.tenant_id AND r.handoff_id = h.id AND r.finished_at IS NULL)
          AND NOT EXISTS (
              SELECT 1 FROM jobs j
              WHERE j.tenant_id = h.tenant_id AND j.id = h.dispatching_by AND j.status IN ('queued', 'running'))
        LIMIT 200
        """,
        now - DISPATCH_STALE_AFTER,
    )
    for handoff in stale:
        try:
            await mark_uncertain(handoff["tenant_id"], handoff)
            counts["uncertain"] += 1
        except Exception:
            logger.exception("could not recover interrupted dispatch of handoff %s", handoff["id"])

    agents = await db.fetch(
        """
        SELECT DISTINCT tenant_id, agent_id FROM handoffs
        WHERE state = 'queued' AND dispatching_since IS NULL AND agent_id IS NOT NULL
        LIMIT 1000
        """
    )
    for entry in agents:
        tenant_id, agent_id = entry["tenant_id"], entry["agent_id"]
        try:
            agent = await load_agent(tenant_id, agent_id)
            if agent is None:
                continue
            try:
                adapter = get_adapter(agent["adapter_type"])
            except UnknownAdapterError:
                # The job fails these with a clear message.
                await service.kick_agent_queue(tenant_id, agent_id)
                counts["kicked"] += 1
                continue
            link = await load_link(tenant_id, agent["link_id"])
            waiting = await _waiting(tenant_id, agent_id)
            if not waiting:
                continue
            note = await gate_note(agent, link, adapter)
            if note is None:
                occupying = await _occupying(tenant_id, agent)
                if len(occupying) >= max_active(agent):
                    note = _busy_note(agent, occupying[0])
            if note is None:
                await service.kick_agent_queue(tenant_id, agent_id)
                counts["kicked"] += 1
            else:
                async with db.transaction():
                    await _set_notes(waiting, note)
        except Exception:
            logger.exception("queue sweep failed for agent %s", agent_id)
    return counts


async def sweep(now: datetime | None = None) -> dict[str, int]:
    """The recurring `handoffs.sweep`: leases first, then queues."""
    await managed_runs.recover_pending()
    leases = await service.sweep_leases(now)
    queues = await sweep_queues(now)
    return {**leases, **queues}
