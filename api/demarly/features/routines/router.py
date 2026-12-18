"""REST routes for routines. Every query is scoped to the principal's tenant."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from demarly.auth import Principal, current_principal

from . import service
from .schemas import RoutineCreate, RoutinePatch

router = APIRouter(tags=["routines"])
Owner = Annotated[Principal, Depends(current_principal)]


@router.get("/agents/{agent_id}/routines")
async def list_routines(agent_id: UUID, principal: Owner) -> list[dict[str, Any]]:
    return await service.list_routines(principal.tenant_id, agent_id)


@router.post("/agents/{agent_id}/routines", status_code=201)
async def create_routine(agent_id: UUID, body: RoutineCreate, principal: Owner) -> dict[str, Any]:
    return await service.create_routine(principal, agent_id, body)


@router.get("/routines/{routine_id}")
async def get_routine(routine_id: UUID, principal: Owner) -> dict[str, Any]:
    return await service.get_routine(principal.tenant_id, routine_id)


@router.patch("/routines/{routine_id}")
async def update_routine(routine_id: UUID, body: RoutinePatch, principal: Owner) -> dict[str, Any]:
    return await service.update_routine(principal, routine_id, body)


@router.delete("/routines/{routine_id}", status_code=204)
async def delete_routine(routine_id: UUID, principal: Owner) -> Response:
    await service.delete_routine(principal, routine_id)
    return Response(status_code=204)


@router.post("/routines/{routine_id}/run", status_code=202)
async def run_now(routine_id: UUID, principal: Owner) -> dict[str, Any]:
    return await service.run_now(principal, routine_id)


@router.post("/routines/{routine_id}/enable")
async def enable(routine_id: UUID, principal: Owner) -> dict[str, Any]:
    return await service.set_enabled(principal, routine_id, True)


@router.post("/routines/{routine_id}/pause")
async def pause(routine_id: UUID, principal: Owner) -> dict[str, Any]:
    return await service.set_enabled(principal, routine_id, False)


@router.get("/routines/{routine_id}/runs")
async def list_runs(routine_id: UUID, principal: Owner, limit: int = Query(20, ge=1, le=100)) -> list[dict[str, Any]]:
    return await service.list_runs(principal.tenant_id, routine_id, limit=limit)
