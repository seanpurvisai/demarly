"""REST and SSE routes for Desk threads. Contract: docs/build/API-orchestration.md."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from demarly.auth import Principal, current_principal
from demarly.errors import NotFound
from demarly.events import Replay, sse_response, thread_topic

from . import reviews, service
from .schemas import MessagePost, ReviewPost, ThreadCreate, ThreadPatch

router = APIRouter(prefix="/desk", tags=["desk"])


async def _thread(tenant_id: UUID, thread_id: UUID) -> dict[str, Any]:
    thread = await service.get_thread(tenant_id, thread_id)
    if thread is None:
        raise NotFound("Thread not found.")
    return thread


@router.get("/threads")
async def list_threads(
    archived: Literal["false", "true", "all"] = "false",
    limit: int = Query(100, ge=1, le=500),
    principal: Principal = Depends(current_principal),
) -> list[dict[str, Any]]:
    return await service.list_threads(principal.tenant_id, archived=archived, limit=limit)


@router.post("/threads", status_code=201)
async def create_thread(body: ThreadCreate, principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    return await service.create_thread(principal.tenant_id, title=body.title, created_by=principal.user_id)


@router.get("/threads/{thread_id}")
async def get_thread(thread_id: UUID, principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    return await _thread(principal.tenant_id, thread_id)


@router.patch("/threads/{thread_id}")
async def update_thread(
    thread_id: UUID, body: ThreadPatch, principal: Principal = Depends(current_principal)
) -> dict[str, Any]:
    return await service.update_thread(principal.tenant_id, thread_id, title=body.title, archived=body.archived)


@router.get("/threads/{thread_id}/messages")
async def list_messages(
    thread_id: UUID,
    after: int = Query(0, ge=0),
    limit: int = Query(500, ge=1, le=1000),
    principal: Principal = Depends(current_principal),
) -> list[dict[str, Any]]:
    await _thread(principal.tenant_id, thread_id)
    return await service.list_messages(principal.tenant_id, thread_id, after=after, limit=limit)


@router.post("/threads/{thread_id}/reviews", status_code=201)
async def post_review(
    thread_id: UUID, body: ReviewPost, principal: Principal = Depends(current_principal)
) -> dict[str, Any]:
    return await reviews.request_review(principal.tenant_id, thread_id, body, user_id=principal.user_id)


@router.post("/threads/{thread_id}/messages", status_code=201)
async def post_message(
    thread_id: UUID, body: MessagePost, principal: Principal = Depends(current_principal)
) -> dict[str, Any]:
    return await service.post_user_message(principal.tenant_id, thread_id, text=body.text, user_id=principal.user_id)


def messages_replay(tenant_id: UUID, thread_id: UUID) -> Replay:
    """Stored messages after a sequence number, as the frames the stream sends."""

    async def replay(after_seq: int) -> list[dict[str, Any]]:
        frames = []
        while True:
            messages = await service.list_messages(tenant_id, thread_id, after=after_seq, limit=1000)
            frames.extend({"event": "message", "payload": {"message": m}, "seq": m["seq"]} for m in messages)
            if len(messages) < 1000:
                return frames
            after_seq = messages[-1]["seq"]

    return replay


@router.get("/threads/{thread_id}/events")
async def thread_events(
    thread_id: UUID,
    request: Request,
    after: int | None = Query(None, ge=0),
    principal: Principal = Depends(current_principal),
):
    """Exact SSE over the thread's message sequence, plus unsequenced `handoff` and `thread` events."""
    tenant_id = principal.tenant_id
    await _thread(tenant_id, thread_id)
    return sse_response(
        request, tenant_id, [thread_topic(thread_id)], replay=messages_replay(tenant_id, thread_id), after=after
    )
