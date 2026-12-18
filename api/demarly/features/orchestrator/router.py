from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends

from demarly.auth import Principal, current_principal

from . import service, settings
from .schemas import ChoiceRequest, RouterTest, RouterTestResult, SettingsUpdate, SettingsView

router = APIRouter(prefix="/orchestrator", tags=["orchestrator"])
Owner = Annotated[Principal, Depends(current_principal)]


@router.get("/settings")
async def get_settings(principal: Owner) -> SettingsView:
    config, source = await settings.load(principal.tenant_id)
    return config.view(source)


@router.put("/settings")
async def put_settings(body: SettingsUpdate, principal: Owner) -> SettingsView:
    return await settings.save(principal.tenant_id, body)


@router.post("/test")
async def test_router(body: RouterTest, principal: Owner) -> RouterTestResult:
    return await service.test_message(principal.tenant_id, body.message, body.thread_id)


@router.post("/choices/{message_id}")
async def resolve_choice(message_id: UUID, body: ChoiceRequest, principal: Owner) -> dict[str, Any]:
    return await service.resolve_choice(principal.tenant_id, message_id, body.agent_id)
