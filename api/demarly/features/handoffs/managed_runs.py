"""Submit one stable run to a bound VM and copy its journal into Desk."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid5

from demarly import db
from demarly.adapters.base import DispatchContext, DispatchResult, StopResult, get_adapter
from demarly.adapters.boat_managed import ADAPTER_TYPE
from demarly.adapters.runs_http import build_input
from demarly.features.managed_agents.boat import BoatProvider
from demarly.features.managed_agents.provider import (
    MAX_EVENTS_PER_PAGE,
    MAX_INPUT_BYTES,
    ManagedProvider,
    ProviderError,
    configured_provider_name,
    get_provider,
)
from demarly.jobs import enqueue

from . import service
from .states import CANCELLED, DONE, FAILED, QUEUED, SENT, STOP_REQUESTED, TERMINAL_STATES, WORKING

JOB_KIND = "handoffs.managed_run"
RUN_LIMIT = timedelta(minutes=15)
TEXT_LIMIT = 32_000
# These open the text because reviews, thread recaps and routines keep only the start of a result.
SHORTENED = f"[Shortened: only the first part of this text is kept here, up to {TEXT_LIMIT:,} characters.]\n\n"
SHORTENED_RESULT = (
    f"[Shortened: this result is longer than {TEXT_LIMIT:,} characters, so its end is missing here. "
    "The handoff's timeline has the text as the agent sent it.]\n\n"
)

_MAYBE_BILLED = "The attempt may still have been billed, so Demarly does not send the handoff again by itself."
_RUN_FAILED = "The managed runtime ended the run before completing it."
# Codes from runtime/managed-agent (README, "Events"). Only this wording reaches the user: the detail
# after the code is provider text and stays in the VM's journal.
_RUN_FAILURES = {
    "model_auth_failed": "The model provider rejected the agent's API key or its access to this model. "
    "Check the key and its permissions, then send the handoff again.",
    "model_credits_exhausted": "The model provider account or API key is out of credits. "
    "Add credits or raise the key's limit, then send the handoff again.",
    "model_content_refused": "The model provider's content filter stopped this run. "
    "Rephrase the brief or choose another model, then send the handoff again.",
    "model_rate_limited": "The model provider is limiting requests right now. "
    "Wait a few minutes, then send the handoff again.",
    "model_not_found": "The model provider does not offer this agent's model. "
    "Choose another model for the agent, then send the handoff again.",
    "model_not_allowed": "This agent's runtime does not allow its chosen model. "
    "Choose another model for the agent, then send the handoff again.",
    "model_timeout": f"The connection to the model provider failed or timed out. {_MAYBE_BILLED}",
    "model_error": f"The model provider reported an error before the answer was complete. {_MAYBE_BILLED}",
    "model_empty_reply": f"The model returned no text. {_MAYBE_BILLED}",
    "model_output_limit": "The model reached its output limit before writing an answer. "
    f"Ask for a smaller piece of work or choose another model. {_MAYBE_BILLED}",
    "run_deadline_exceeded": f"The model did not finish within the run's time limit. {_MAYBE_BILLED}",
    "interrupted by a runtime restart": f"The managed agent restarted during the run. {_MAYBE_BILLED}",
}

_NOT_SET_UP = (
    "The managed agent's runtime is not set up correctly, so the run was not started. "
    "Check the agent's details, then send the handoff again."
)
# Refusals that repeat for this unchanged request. The runtime looks for an existing run before it
# gives any of them except invalid_payload, which depends only on the request, so an earlier attempt
# with a lost acknowledgement cannot be running. Anything else keeps retrying until RUN_LIMIT.
_REFUSALS = {
    "invalid_payload": "The managed agent's runtime rejected this handoff as invalid, so the run was not started.",
    "model_not_allowed": _RUN_FAILURES["model_not_allowed"],
    "credential_missing": _NOT_SET_UP,
    "config_invalid": _NOT_SET_UP,
    "engine_unavailable": _NOT_SET_UP,
}
_TOO_LARGE = (
    f"This handoff is too large for a managed agent (the limit is {MAX_INPUT_BYTES // 1024} KB, including the "
    "thread context), so the run was not started. Shorten the brief or split it into smaller handoffs."
)


def _bounded(text: str, notice: str) -> str:
    text = text.replace("\x00", "")
    return text if len(text) <= TEXT_LIMIT else notice + text[: TEXT_LIMIT - len(notice)]


async def ready_binding(tenant_id: UUID, agent_id: UUID, *, lock: bool = False) -> dict[str, Any] | None:
    name = configured_provider_name()
    if name is None:
        return None
    return await db.fetchrow(
        """
        SELECT sandbox_id, model_id, config_revision FROM managed_agents
        WHERE tenant_id = $1 AND agent_id = $2 AND provider = $3 AND state = 'ready' AND sandbox_id IS NOT NULL
        """
        + (" FOR UPDATE" if lock else ""),
        tenant_id,
        agent_id,
        name,
    )


def provider(tenant_id: UUID, row: dict[str, Any]) -> ManagedProvider | None:
    return get_provider(tenant_id) if row["provider"] == configured_provider_name() else None


async def has_settling_run(tenant_id: UUID, agent_id: UUID) -> bool:
    return bool(
        await db.fetchval(
            """
        SELECT 1 FROM managed_agent_runs r
        JOIN handoffs h ON h.tenant_id = r.tenant_id AND h.id = r.handoff_id
        WHERE r.tenant_id = $1 AND r.agent_id = $2 AND r.finished_at IS NULL
          AND h.state = ANY($3::text[])
        """,
            tenant_id,
            agent_id,
            sorted(TERMINAL_STATES | {STOP_REQUESTED}),
        )
    )


async def reserve(handoff: dict[str, Any], binding: dict[str, Any]) -> None:
    """Called in the claim transaction while the managed binding is locked."""
    tenant_id, agent_id, handoff_id = handoff["tenant_id"], handoff["agent_id"], handoff["id"]
    revision = binding["config_revision"]
    session_id = uuid5(agent_id, f"{handoff['thread_id'] or handoff_id}:{revision}")
    await db.execute(
        """
        INSERT INTO managed_agent_runs
            (tenant_id, agent_id, handoff_id, sandbox_id, model_id, config_revision, session_id, input)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
        """,
        tenant_id,
        agent_id,
        handoff_id,
        binding["sandbox_id"],
        binding["model_id"],
        revision,
        session_id,
        build_input(handoff),
    )
    await enqueue(JOB_KIND, {"handoff_id": str(handoff_id)}, tenant_id=tenant_id, dedupe_key=str(handoff_id))


async def _receipt(tenant_id: UUID, handoff_id: UUID, *, lock: bool = False) -> dict[str, Any] | None:
    return await db.fetchrow(
        """
        SELECT r.*, h.state AS handoff_state, h.thread_id, m.provider
        FROM managed_agent_runs r
        JOIN handoffs h ON h.tenant_id = r.tenant_id AND h.id = r.handoff_id AND h.agent_id = r.agent_id
        JOIN managed_agents m ON m.tenant_id = r.tenant_id AND m.agent_id = r.agent_id AND m.sandbox_id = r.sandbox_id
        WHERE r.tenant_id = $1 AND r.handoff_id = $2 AND r.finished_at IS NULL
        """
        + (" FOR UPDATE OF h, r" if lock else ""),
        tenant_id,
        handoff_id,
    )


async def _acknowledge(row: dict[str, Any]) -> None:
    tenant_id, handoff_id, run_id = row["tenant_id"], row["handoff_id"], str(row["run_id"])
    await db.execute(
        """
        UPDATE managed_agent_runs SET acknowledged_at = coalesce(acknowledged_at, now())
        WHERE tenant_id = $1 AND handoff_id = $2
        """,
        tenant_id,
        handoff_id,
    )
    if row["handoff_state"] == QUEUED:
        await service.advance(tenant_id, handoff_id, SENT, fields={"remote_id": run_id})
        await service.advance(tenant_id, handoff_id, WORKING)
        if row["thread_id"] is not None:
            from .dispatch import save_session

            await save_session(tenant_id, row["agent_id"], row["thread_id"], str(row["session_id"]), ADAPTER_TYPE)


async def submit(tenant_id: UUID, handoff_id: UUID) -> DispatchResult:
    """A lost acknowledgement can be retried with this receipt's identical request. A refusal that
    would only repeat ends the handoff now instead of at its recovery deadline."""
    async with db.transaction():
        row = await _receipt(tenant_id, handoff_id, lock=True)
        if row is None or row["handoff_state"] != QUEUED:
            return DispatchResult("cancelled")
        transport = provider(tenant_id, row)
        if transport is None:
            return DispatchResult("failed", error_code="provider_unavailable", retryable=True)
        await db.execute(
            """
            UPDATE managed_agent_runs SET requested_at = coalesce(requested_at, now())
            WHERE tenant_id = $1 AND handoff_id = $2
            """,
            tenant_id,
            handoff_id,
        )

    payload = {key: str(row[key]) for key in ("run_id", "session_id", "model_id", "input")}
    sandbox_id = row["sandbox_id"]
    try:
        try:
            response = await transport.command(sandbox_id, "start_run", payload)
        except ProviderError as exc:
            if exc.code != "model_not_allowed" or not isinstance(transport, BoatProvider):
                raise
            if not await transport.upgrade_for_model(sandbox_id, row["agent_id"]):
                raise
            current = await _receipt(tenant_id, handoff_id)
            if current is None or current["handoff_state"] != QUEUED:
                return DispatchResult("cancelled")
            response = await transport.command(sandbox_id, "start_run", payload)
    except ProviderError as exc:
        if exc.code not in _REFUSALS or exc.retryable or exc.ambiguous:
            raise
        return await _refuse(tenant_id, handoff_id, exc)
    if response.get("run_id") != payload["run_id"] or response.get("session_id") != payload["session_id"]:
        raise ValueError("Managed runtime returned an invalid run acknowledgement.")
    async with db.transaction():
        current = await _receipt(tenant_id, handoff_id, lock=True)
        if current is None:
            return DispatchResult("cancelled")
        await _acknowledge(current)
    return DispatchResult("sent", remote_id=payload["run_id"], session_id=payload["session_id"], delivered=True)


async def _finish(row: dict[str, Any], state: str, *, text: str | None = None, reason: str | None = None) -> None:
    tenant_id, handoff_id = row["tenant_id"], row["handoff_id"]
    await db.execute(
        "UPDATE managed_agent_runs SET finished_at = now() WHERE tenant_id = $1 AND handoff_id = $2",
        tenant_id,
        handoff_id,
    )
    await service.finalize(
        tenant_id,
        handoff_id,
        state,
        result={"summary": text or "", "citations": []} if state == DONE else None,
        error=reason if state == FAILED else None,
        reason=reason,
    )
    await service.kick_agent_queue(tenant_id, row["agent_id"])


async def _refuse(tenant_id: UUID, handoff_id: UUID, exc: ProviderError) -> DispatchResult:
    async with db.transaction():
        row = await _receipt(tenant_id, handoff_id, lock=True)
        if row is None:
            return DispatchResult("cancelled")
        if row["acknowledged_at"] is not None:
            raise exc  # Another worker's attempt was accepted: follow that run.
        reason = _REFUSALS[exc.code]
        if exc.code == "invalid_payload" and len(row["input"].encode()) > MAX_INPUT_BYTES:
            reason = _TOO_LARGE
        stopping = row["handoff_state"] == STOP_REQUESTED
        await _finish(row, CANCELLED if stopping else FAILED, reason=reason)
    return DispatchResult("failed", error=reason, error_code=exc.code)


async def cancel_remote(tenant_id: UUID, handoff_id: UUID) -> StopResult:
    """Once submission was attempted, the runtime can fence late delivery with a cancel receipt."""
    row = await _receipt(tenant_id, handoff_id)
    transport = provider(tenant_id, row) if row else None
    if row is None or transport is None or row["requested_at"] is None:
        return StopResult(False, "Stop requested. Waiting for the managed runtime to confirm.")
    reply = await transport.command(row["sandbox_id"], "cancel_run", {"run_id": str(row["run_id"])})
    if reply.get("confirmed") is not True:
        return StopResult(False, "Stop requested. Waiting for the managed runtime to confirm.")
    async with db.transaction():
        if current := await _receipt(tenant_id, handoff_id, lock=True):
            await _finish(current, CANCELLED, reason="The managed runtime confirmed the stop.")
    return StopResult(True, "The managed runtime confirmed the stop.")


async def _project(tenant_id: UUID, handoff_id: UUID, frames: list[dict[str, Any]]) -> bool:
    """Only advance the cursor in the transaction that writes its transcript and result."""
    async with db.transaction():
        row = await _receipt(tenant_id, handoff_id, lock=True)
        if row is None:
            return True
        if row["acknowledged_at"] is None:
            await _acknowledge(row)
        cursor = row["last_seq"]
        for frame in frames:
            if not isinstance(frame, dict) or type(frame.get("seq")) is not int:
                raise ValueError("Managed runtime returned a malformed event.")
            seq = frame["seq"]
            if seq <= cursor:
                continue
            if seq != cursor + 1:
                raise ValueError("Managed runtime event sequence is missing an event.")
            kind = frame.get("kind")
            if kind not in ("assistant", "result", "cancelled", "failed"):
                raise ValueError("Managed runtime returned an unsupported event.")
            text = frame.get("text", "")
            if not isinstance(text, str):
                raise ValueError("Managed runtime returned malformed event text.")
            await db.execute(
                "UPDATE managed_agent_runs SET last_seq = $3 WHERE tenant_id = $1 AND handoff_id = $2",
                tenant_id,
                handoff_id,
                seq,
            )
            cursor = seq
            stopping = row["handoff_state"] == STOP_REQUESTED or row["handoff_state"] in TERMINAL_STATES
            if kind == "assistant":
                if not stopping:
                    await service.append_event(
                        tenant_id, handoff_id, "assistant", {"text": _bounded(text, SHORTENED)}, renew_lease=True
                    )
                continue
            if stopping:
                await _finish(row, CANCELLED, reason="The managed runtime ended the run.")
            elif kind == "result":
                text = _bounded(text, SHORTENED_RESULT)
                await service.append_event(tenant_id, handoff_id, "result", {"text": text})
                await _finish(row, DONE, text=text)
            else:
                await _finish(row, FAILED, reason=_RUN_FAILURES.get(text.split(":", 1)[0].strip(), _RUN_FAILED))
            return True
        return False


async def _expire(tenant_id: UUID, handoff_id: UUID) -> bool:
    async with db.transaction():
        row = await _receipt(tenant_id, handoff_id, lock=True)
        if row is None:
            return True
        state = CANCELLED if row["handoff_state"] == STOP_REQUESTED else FAILED
        await _finish(row, state, reason="The managed run could not be confirmed before its recovery deadline.")
    return True


async def _read_events(transport: ManagedProvider, row: dict[str, Any]) -> bool:
    reply = await transport.command(
        row["sandbox_id"], "read_run_events", {"run_id": str(row["run_id"]), "after_seq": row["last_seq"]}
    )
    if reply.get("found") is False:
        return False
    frames = reply.get("events")
    if reply.get("found") is not True or not isinstance(frames, list) or len(frames) > MAX_EVENTS_PER_PAGE:
        raise ValueError("Managed runtime returned a malformed event page.")
    return await _project(row["tenant_id"], row["handoff_id"], frames)


async def sync_once(tenant_id: UUID, handoff_id: UUID) -> bool:
    """Return true when no further polling is needed, including after restarting a worker."""
    row = await _receipt(tenant_id, handoff_id)
    if row is None:
        return True
    transport = provider(tenant_id, row)
    expired = row["created_at"] + RUN_LIMIT <= service.utcnow()
    if transport is None:
        return await _expire(tenant_id, handoff_id) if expired else False
    stopping = row["handoff_state"] == STOP_REQUESTED or row["handoff_state"] in TERMINAL_STATES
    if stopping and row["requested_at"] is None:
        async with db.transaction():
            if current := await _receipt(tenant_id, handoff_id, lock=True):
                await _finish(current, CANCELLED, reason="Stopped before submitting to the managed runtime.")
        return True
    if expired:
        if row["requested_at"] is not None:
            try:
                if await _read_events(transport, row):
                    return True
                await transport.command(row["sandbox_id"], "cancel_run", {"run_id": str(row["run_id"])})
            except (ProviderError, ValueError):
                pass  # The deadline bounds recovery when the runtime is unreachable.
        return await _expire(tenant_id, handoff_id)
    if stopping:
        result = await cancel_remote(tenant_id, handoff_id)
        if result.confirmed:
            return True
    if not stopping and row["acknowledged_at"] is None:
        from .dispatch import load_agent

        handoff = await service._require(tenant_id, handoff_id)
        agent = await load_agent(tenant_id, row["agent_id"])
        if agent is None:
            return await _expire(tenant_id, handoff_id)
        adapter = get_adapter(ADAPTER_TYPE)
        sent = await adapter.dispatch(DispatchContext(tenant_id, handoff, agent, None, {}))
        if sent.outcome == "failed" and not sent.retryable:
            return True
    return await _read_events(transport, row)


async def recover_pending() -> None:
    """Re-enqueue unsettled receipts if a dispatch job was exhausted or removed."""
    rows = await db.fetch(
        """
        SELECT r.tenant_id, r.handoff_id FROM managed_agent_runs r
        WHERE r.finished_at IS NULL AND NOT EXISTS (
            SELECT 1 FROM jobs j WHERE j.tenant_id = r.tenant_id AND j.kind = $1
              AND j.dedupe_key = r.handoff_id::text AND j.status IN ('queued', 'running')
        )
        ORDER BY r.created_at LIMIT 100
        """,
        JOB_KIND,
    )
    for row in rows:
        ref = str(row["handoff_id"])
        await enqueue(JOB_KIND, {"handoff_id": ref}, tenant_id=row["tenant_id"], dedupe_key=ref)
