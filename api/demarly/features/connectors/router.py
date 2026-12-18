"""REST for connectors, grants and approvals (docs/build/API-wave1.md §3). Thin: services decide."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Response

from demarly.auth import Principal, current_principal
from demarly.errors import NotFound

from . import approvals, service
from .provider import get_provider
from .schemas import ConnectBody, GrantBody, ToolModeBody

router = APIRouter(tags=["connectors"])


@router.get("/connectors/provider")
async def provider_info(principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    provider = get_provider()
    return {"name": provider.name, "configured": provider.configured, "note": provider.note}


@router.get("/connectors/toolkits")
async def toolkits(q: str | None = None, principal: Principal = Depends(current_principal)) -> list[dict[str, Any]]:
    return await service.list_toolkits(principal.tenant_id, q)


@router.get("/connectors/connections")
async def connections(principal: Principal = Depends(current_principal)) -> list[dict[str, Any]]:
    return await service.list_connections(principal.tenant_id)


@router.post("/connectors/connections", status_code=201)
async def connect(body: ConnectBody, principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    connection, redirect_url = await service.start_connection(
        principal.tenant_id, body.toolkit, body.return_url, user_id=principal.user_id
    )
    return {"connection": connection, "redirect_url": redirect_url}


@router.post("/connectors/connections/{connection_id}/confirm")
async def confirm(connection_id: UUID, principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    return await service.confirm_connection(principal.tenant_id, connection_id, user_id=principal.user_id)


@router.delete("/connectors/connections/{connection_id}", status_code=204)
async def disconnect(connection_id: UUID, principal: Principal = Depends(current_principal)) -> Response:
    await service.delete_connection(principal.tenant_id, connection_id, user_id=principal.user_id)
    return Response(status_code=204)


@router.get("/connectors/connections/{connection_id}/tools")
async def connection_tools(connection_id: UUID, principal: Principal = Depends(current_principal)) -> list[dict]:
    return await service.list_connection_tools(principal.tenant_id, connection_id)


@router.put("/connectors/connections/{connection_id}/tools")
async def set_connection_tools(
    connection_id: UUID, body: ToolModeBody, principal: Principal = Depends(current_principal)
) -> dict[str, Any]:
    return await service.set_tool_mode(
        principal.tenant_id, connection_id, body.mode, body.tools, user_id=principal.user_id
    )


@router.get("/connectors/grants")
async def grants(principal: Principal = Depends(current_principal)) -> list[dict[str, Any]]:
    return await service.list_grants(principal.tenant_id)


@router.put("/connectors/grants")
async def put_grant(body: GrantBody, principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    return await service.put_grant(
        principal.tenant_id,
        link_id=body.link_id,
        resource_type=body.resource_type,
        resource_key=body.resource_key,
        mode=body.mode,
        tools=body.tools,
        user_id=principal.user_id,
    )


@router.get("/approvals")
async def list_approvals(
    status: str | None = None, principal: Principal = Depends(current_principal)
) -> list[dict[str, Any]]:
    return await approvals.list_approvals(principal.tenant_id, status=status or None)


@router.get("/approvals/{approval_id}")
async def get_approval(approval_id: UUID, principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    found = await approvals.get_approval(principal.tenant_id, approval_id)
    if found is None:
        raise NotFound("Approval not found.")
    return found


@router.post("/approvals/{approval_id}/approve")
async def approve(approval_id: UUID, principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    return await approvals.decide_approval(principal.tenant_id, approval_id, approve=True, decided_by=principal.user_id)


@router.post("/approvals/{approval_id}/reject")
async def reject(approval_id: UUID, principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    return await approvals.decide_approval(
        principal.tenant_id, approval_id, approve=False, decided_by=principal.user_id
    )
