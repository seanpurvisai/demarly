"""Routes owned by the foundation: health, me, activity feed, tenant event stream."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from demarly import __version__, db, events, jobs
from demarly.activity import list_activity
from demarly.adapters.base import registered_adapters
from demarly.auth import Principal, current_principal
from demarly.config import get_settings
from demarly.errors import NotFound
from demarly.events import TOPIC_TENANT, Event, sse_response
from demarly.mcp.registry import all_tools

router = APIRouter(tags=["core"])


class UserOut(BaseModel):
    id: UUID
    email: str
    name: str


class TenantOut(BaseModel):
    id: UUID
    name: str
    slug: str | None
    timezone: str


class FeatureFlags(BaseModel):
    composio: bool  # False = connectors run on the offline FakeProvider
    router_model: bool  # False = rules and choice card only
    embeddings: bool  # False = keyword search only
    local_agent_urls: bool  # True = agent URLs may point at localhost


class Installed(BaseModel):
    features: list[str]
    adapters: list[str]
    mcp_tools: list[str]
    mcp_endpoint: bool


class MeOut(BaseModel):
    user: UserOut
    tenant: TenantOut
    auth_mode: str
    features: FeatureFlags
    installed: Installed
    public_api_url: str
    version: str


class ActivityItem(BaseModel):
    id: UUID
    seq: int
    actor_type: str
    actor_id: UUID | None
    action: str
    entity_type: str | None
    entity_id: str | None
    details: dict[str, Any]
    created_at: datetime


class ActivityPage(BaseModel):
    items: list[ActivityItem]
    has_more: bool


@router.get("/health")
async def health(request: Request) -> JSONResponse:
    """Liveness and database check. No authentication."""
    body: dict[str, Any] = {
        "status": "ok",
        "version": __version__,
        "time": datetime.now(UTC).isoformat(),
        "events": {"connected": events.hub_running() and events.get_hub().connected},
        "jobs": {"worker": jobs.worker_running(), "handlers": len(jobs.registered_handlers())},
    }
    started = time.perf_counter()
    try:
        applied = {r["name"] for r in await db.fetch("SELECT name FROM schema_migrations")}
    except Exception as exc:
        body["status"] = "unavailable"
        body["db"] = {"ok": False, "error": type(exc).__name__}
        return JSONResponse(body, status_code=503)
    known: list[str] = getattr(request.app.state, "migration_files", [])
    body["db"] = {"ok": True, "latency_ms": round((time.perf_counter() - started) * 1000, 2)}
    body["migrations"] = {"applied": len(applied), "pending": [name for name in known if name not in applied]}
    return JSONResponse(body)


@router.get("/me", response_model=MeOut)
async def me(request: Request, principal: Principal = Depends(current_principal)) -> MeOut:
    """Who is signed in, their workspace, and which optional integrations are configured."""
    settings = get_settings()
    row = await db.fetchrow(
        """
        SELECT u.id AS user_id, u.email, u.name AS user_name,
               t.id AS tenant_id, t.name AS tenant_name, t.slug, t.timezone
        FROM tenants t JOIN users u ON u.id = $2
        WHERE t.id = $1
        """,
        principal.tenant_id,
        principal.user_id,
    )
    if row is None:
        raise NotFound("Workspace not found.")
    discovered = getattr(request.app.state, "discovered", None)
    return MeOut(
        user=UserOut(id=row["user_id"], email=row["email"], name=row["user_name"]),
        tenant=TenantOut(id=row["tenant_id"], name=row["tenant_name"], slug=row["slug"], timezone=row["timezone"]),
        auth_mode=settings.auth_mode,
        features=FeatureFlags(
            composio=settings.composio_configured,
            router_model=settings.router_model_configured,
            embeddings=settings.embeddings_configured,
            local_agent_urls=settings.allow_local_agent_urls,
        ),
        installed=Installed(
            features=list(discovered.features) if discovered else [],
            adapters=sorted(registered_adapters()),
            mcp_tools=[tool.name for tool in all_tools()],
            mcp_endpoint=bool(discovered and "demarly.mcp.server" in discovered.modules),
        ),
        public_api_url=settings.public_api_url.rstrip("/"),
        version=__version__,
    )


@router.get("/activity", response_model=ActivityPage)
async def activity(
    principal: Principal = Depends(current_principal),
    after: int | None = Query(None, ge=0, description="Return rows newer than this seq, oldest first."),
    before: int | None = Query(None, ge=0, description="Return rows older than this seq, newest first."),
    limit: int = Query(50, ge=1, le=200),
    entity_type: str | None = Query(None, max_length=64),
    entity_id: str | None = Query(None, max_length=128),
    action: str | None = Query(None, max_length=64, description="Action prefix, e.g. `mcp.`"),
) -> ActivityPage:
    """The workspace activity feed, paged by `seq`. Newest first unless `after` is given."""
    rows = await list_activity(
        principal.tenant_id,
        after=after,
        before=before,
        limit=limit + 1,
        entity_type=entity_type,
        entity_id=entity_id,
        action_prefix=action,
    )
    return ActivityPage(items=[ActivityItem(**row) for row in rows[:limit]], has_more=len(rows) > limit)


@router.get("/events")
async def tenant_events(
    request: Request,
    principal: Principal = Depends(current_principal),
    after: int | None = Query(None, ge=0, description="Replay activity newer than this seq first."),
):
    """Server-sent events on the `tenant` topic: activity, agent status, approvals.

    Activity events carry their `seq` as the SSE id, so a reconnecting browser resumes without a gap.
    Other events have no id; after a `resync` event the client should refetch what it shows.
    """
    tenant_id = principal.tenant_id

    async def replay(after_seq: int) -> list[Event]:
        rows = await list_activity(tenant_id, after=after_seq, limit=200)
        return [Event(tenant_id, TOPIC_TENANT, "activity", row, row["seq"]) for row in rows]

    return sse_response(request, tenant_id, [TOPIC_TENANT], replay=replay, after=after, contiguous=False)
