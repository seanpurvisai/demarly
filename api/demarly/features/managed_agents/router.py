from contextlib import asynccontextmanager
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Header

from demarly.auth import Principal, current_principal
from demarly.features.agents.schemas import Agent

from . import service
from .provider import configure_boat_provider
from .schemas import Accepted, Create, Operation, Patch

router = APIRouter(prefix="/managed-agents", tags=["managed agents"])
Owner = Annotated[Principal, Depends(current_principal)]


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with configure_boat_provider():
        yield


@router.get("/options")
async def options(principal: Owner) -> dict:
    return await service.options()


@router.post("", status_code=202)
async def create(
    body: Create, principal: Owner, idempotency_key: Annotated[str, Header(pattern=r"^[A-Za-z0-9._:-]{1,128}$")]
) -> Accepted:
    return await service.create(principal, body, idempotency_key)


@router.get("/operations/{operation_id}")
async def operation(operation_id: UUID, principal: Owner) -> Operation:
    return await service.operation(principal.tenant_id, operation_id)


@router.patch("/{agent_id}")
async def patch(agent_id: UUID, body: Patch, principal: Owner) -> Agent:
    return await service.patch(principal, agent_id, body)


@router.post("/{agent_id}/{action}", status_code=202)
async def change(agent_id: UUID, action: Literal["start", "stop", "retry", "restart"], principal: Owner) -> Accepted:
    return await service.action(principal, agent_id, action)


@router.delete("/{agent_id}", status_code=202)
async def delete(agent_id: UUID, principal: Owner) -> Accepted:
    return await service.action(principal, agent_id, "delete")
