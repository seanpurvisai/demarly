"""REST routes for handoffs and the "Needs you" list. Contract: docs/build/API-orchestration.md."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from demarly.auth import Principal, current_principal
from demarly.errors import NotFound
from demarly.events import Replay, handoff_topic, sse_response

from . import needs_you as needs_you_module
from . import service
from .schemas import HandoffCreate, TextBody

router = APIRouter(tags=["handoffs"])


async def _handoff_id(tenant_id: UUID, ref: str) -> UUID:
    """`{handoff_id}` in a path is the uuid or the public id (`ho_...`)."""
    handoff_id = await service.resolve_ref(tenant_id, ref)
    if handoff_id is None:
        raise NotFound("Handoff not found.")
    return handoff_id


@router.get("/handoffs")
async def list_handoffs(
    state: str | None = Query(None, description="One state, several separated by commas, or `open` / `closed`."),
    agent_id: UUID | None = None,
    thread_id: UUID | None = None,
    limit: int = Query(100, ge=1, le=500),
    principal: Principal = Depends(current_principal),
) -> list[dict[str, Any]]:
    return await service.list_handoffs(
        principal.tenant_id,
        states=service.parse_states(state),
        agent_id=agent_id,
        thread_id=thread_id,
        limit=limit,
    )


@router.post("/handoffs", status_code=201)
async def create_handoff(body: HandoffCreate, principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    return await service.create_handoff(
        principal.tenant_id,
        agent_id=body.agent_id,
        title=body.title,
        brief=body.brief,
        thread_id=body.thread_id,
        created_by_type="user",
        created_by_id=principal.user_id,
        idempotency_key=body.idempotency_key,
    )


@router.get("/needs-you")
async def needs_you(principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    return await needs_you_module.needs_you(principal.tenant_id)


@router.get("/handoffs/{handoff_id}")
async def get_handoff(handoff_id: str, principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    found = await service.get_handoff(principal.tenant_id, await _handoff_id(principal.tenant_id, handoff_id))
    if found is None:
        raise NotFound("Handoff not found.")
    return found


@router.get("/handoffs/{handoff_id}/events")
async def list_events(
    handoff_id: str,
    after: int = Query(0, ge=0),
    limit: int = Query(500, ge=1, le=2000),
    principal: Principal = Depends(current_principal),
) -> list[dict[str, Any]]:
    resolved = await _handoff_id(principal.tenant_id, handoff_id)
    return await service.list_events(principal.tenant_id, resolved, after=after, limit=limit)


def events_replay(tenant_id: UUID, handoff_id: UUID) -> Replay:
    """Stored events after a sequence number, as the frames the stream sends."""

    async def replay(after_seq: int) -> list[dict[str, Any]]:
        frames = []
        while True:
            events = await service.list_events(tenant_id, handoff_id, after=after_seq, limit=2000)
            frames.extend({"event": "event", "payload": {"event": e}, "seq": e["seq"]} for e in events)
            if len(events) < 2000:
                return frames
            after_seq = events[-1]["seq"]

    return replay


@router.get("/handoffs/{handoff_id}/stream")
async def stream_events(
    handoff_id: str,
    request: Request,
    after: int | None = Query(None, ge=0),
    principal: Principal = Depends(current_principal),
):
    """Exact SSE over the handoff's event sequence, plus unsequenced `handoff` snapshots."""
    tenant_id = principal.tenant_id
    resolved = await _handoff_id(tenant_id, handoff_id)
    return sse_response(
        request, tenant_id, [handoff_topic(resolved)], replay=events_replay(tenant_id, resolved), after=after
    )


@router.post("/handoffs/{handoff_id}/cancel")
async def cancel_handoff(handoff_id: str, principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    resolved = await _handoff_id(principal.tenant_id, handoff_id)
    return await service.cancel_handoff(principal.tenant_id, resolved, requested_by=principal.user_id)


@router.post("/handoffs/{handoff_id}/answer")
async def answer_handoff(
    handoff_id: str, body: TextBody, principal: Principal = Depends(current_principal)
) -> dict[str, Any]:
    resolved = await _handoff_id(principal.tenant_id, handoff_id)
    return await service.answer_handoff(principal.tenant_id, resolved, text=body.text, answered_by=principal.user_id)


@router.post("/handoffs/{handoff_id}/follow-up")
async def follow_up(
    handoff_id: str, body: TextBody, principal: Principal = Depends(current_principal)
) -> dict[str, Any]:
    resolved = await _handoff_id(principal.tenant_id, handoff_id)
    return await service.add_follow_up(
        principal.tenant_id, resolved, text=body.text, created_by=principal.user_id, post_to_thread=True
    )


@router.post("/handoffs/{handoff_id}/acknowledge")
async def acknowledge(handoff_id: str, principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    resolved = await _handoff_id(principal.tenant_id, handoff_id)
    return await service.acknowledge(principal.tenant_id, resolved)
