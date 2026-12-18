from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response

from demarly.auth import Principal, current_principal

from . import connect_service, delivery, link_service, service, setup
from .connect_schemas import ConnectAttempt, ConnectCreate, DeliveryChoice, RoutineWake
from .schemas import (
    AdapterInfo,
    Agent,
    AgentCreate,
    AgentPatch,
    AgentTestResult,
    Link,
    LinkCreate,
    LinkPatch,
    LinkSetup,
    MintedToken,
    OrgNode,
    Positions,
    Token,
    TokenCreate,
    VerifyResult,
)

router = APIRouter(tags=["agents"])
Owner = Annotated[Principal, Depends(current_principal)]


@router.post("/connect-attempts", status_code=201)
async def create_connect_attempt(body: ConnectCreate, principal: Owner, response: Response) -> ConnectAttempt:
    response.headers["Cache-Control"] = "no-store"
    return await connect_service.create_attempt(principal, body)


@router.get("/connect-attempts")
async def list_connect_attempts(principal: Owner, response: Response) -> list[ConnectAttempt]:
    response.headers["Cache-Control"] = "no-store"
    return await connect_service.list_active(principal.tenant_id)


@router.get("/connect-attempts/{id}")
async def get_connect_attempt(id: UUID, principal: Owner, response: Response) -> ConnectAttempt:
    response.headers["Cache-Control"] = "no-store"
    return await connect_service.get_attempt(principal.tenant_id, id)


@router.post("/connect-attempts/{id}/cancel")
async def cancel_connect_attempt(id: UUID, principal: Owner) -> ConnectAttempt:
    return await connect_service.cancel_attempt(principal.tenant_id, id)


@router.post("/connect-attempts/{id}/wake")
async def test_routine_wake(id: UUID, body: RoutineWake, principal: Owner) -> ConnectAttempt:
    return await delivery.grok_test(principal.tenant_id, id, body)


@router.post("/connect-attempts/{id}/delivery")
async def choose_delivery(id: UUID, body: DeliveryChoice, principal: Owner) -> ConnectAttempt:
    return await delivery.choose(principal.tenant_id, id, body)


@router.get("/links")
async def list_links(principal: Owner) -> list[Link]:
    return await link_service.list_links(principal.tenant_id)


@router.post("/links", status_code=201)
async def create_link(body: LinkCreate, principal: Owner) -> Link:
    return await link_service.create_link(principal, body)


@router.get("/links/{id}")
async def get_link(id: UUID, principal: Owner) -> Link:
    return await link_service.link_view(principal.tenant_id, id)


@router.patch("/links/{id}")
async def update_link(id: UUID, body: LinkPatch, principal: Owner) -> Link:
    return await link_service.update_link(principal, id, body)


@router.delete("/links/{id}", status_code=204)
async def delete_link(id: UUID, principal: Owner) -> None:
    await link_service.delete_link(principal, id)


@router.get("/links/{id}/tokens")
async def list_tokens(id: UUID, principal: Owner) -> list[Token]:
    return await link_service.list_tokens(principal.tenant_id, id)


@router.post("/links/{id}/tokens", status_code=201)
async def mint_token(id: UUID, body: TokenCreate, response: Response, principal: Owner) -> MintedToken:
    response.headers["Cache-Control"] = "no-store"
    return await link_service.mint_token(principal, id, body)


@router.delete("/links/{id}/tokens/{token_id}", status_code=204)
async def revoke_token(id: UUID, token_id: UUID, principal: Owner) -> None:
    await link_service.revoke_token(principal, id, token_id)


@router.get("/links/{id}/setup")
async def get_setup(id: UUID, principal: Owner) -> LinkSetup:
    return setup.build_setup(await link_service.require_link(principal.tenant_id, id))


@router.post("/links/{id}/verify", response_model_exclude_none=True)
async def verify_link(id: UUID, principal: Owner) -> VerifyResult:
    return await link_service.verify_link(principal.tenant_id, id)


@router.get("/adapters", response_model_exclude_unset=True)
async def list_adapters(principal: Owner) -> list[AdapterInfo]:
    return service.list_adapters()


@router.get("/agents")
async def list_agents(principal: Owner) -> list[Agent]:
    return await service.list_agents(principal.tenant_id)


@router.post("/agents", status_code=201)
async def create_agent(body: AgentCreate, principal: Owner) -> Agent:
    return await service.create_agent(principal, body)


@router.get("/agents/org")
async def organisation(principal: Owner) -> list[OrgNode]:
    return await service.organisation(principal.tenant_id)


@router.put("/agents/positions", status_code=204)
async def save_positions(body: Positions, principal: Owner) -> None:
    await service.save_positions(principal, body.positions)


@router.delete("/agents/positions", status_code=204)
async def clear_positions(principal: Owner) -> None:
    await service.clear_positions(principal)


@router.get("/agents/{id}")
async def get_agent(id: UUID, principal: Owner) -> Agent:
    return await service.agent_view(principal.tenant_id, id)


@router.get("/agents/{id}/automatic-checking")
async def get_automatic_checking(id: UUID, principal: Owner, response: Response) -> ConnectAttempt:
    response.headers["Cache-Control"] = "no-store"
    return await connect_service.grok_attempt_for_agent(principal.tenant_id, id)


@router.patch("/agents/{id}")
async def update_agent(id: UUID, body: AgentPatch, principal: Owner) -> Agent:
    return await service.update_agent(principal, id, body)


@router.delete("/agents/{id}", status_code=204)
async def delete_agent(id: UUID, principal: Owner) -> None:
    await service.delete_agent(principal, id)


@router.post("/agents/{id}/pause")
async def pause_agent(id: UUID, principal: Owner) -> Agent:
    return await service.set_paused(principal, id, paused=True)


@router.post("/agents/{id}/resume")
async def resume_agent(id: UUID, principal: Owner) -> Agent:
    return await service.set_paused(principal, id, paused=False)


@router.post("/agents/{id}/test")
async def test_agent_adapter(id: UUID, principal: Owner) -> AgentTestResult:
    return await service.test_adapter(principal.tenant_id, id)
