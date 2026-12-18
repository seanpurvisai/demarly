"""Owner-only doorbell setup, controls and diagnostics."""

from uuid import UUID

from fastapi import APIRouter, Depends, Response

from demarly.auth import Principal, current_principal
from demarly.errors import Conflict, NotFound

from . import hosted_setup, service
from .browser import Target
from .cloudflare import BrowserRunError, CloudflareBrowser
from .schemas import DoorbellSignIn, DoorbellStatus

router = APIRouter(prefix="/doorbell", tags=["doorbell"])
_NO_STORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


@router.get("/{agent}", response_model_exclude_none=True)
async def status(agent: str, response: Response, owner: Principal = Depends(current_principal)) -> DoorbellStatus:
    response.headers.update(_NO_STORE)
    selected = await service.owner_agent(owner.tenant_id, agent)
    row = await service.session_status(owner.tenant_id, selected["id"])
    hosted = hosted_setup.hosted_target(selected)
    return DoorbellStatus(
        status=("needs_attention" if row["attention"] else "saved") if row else "disconnected",
        target=row["target"] if row else None,
        reason=row["attention"] if row else None,
        has_screenshot=bool(row and row["has_screenshot"]),
        hosted_target=hosted.name if hosted else None,
        enabled=bool(row and not row["attention"] and selected["enabled"]) if hosted else None,
    )


def _target(selected: dict) -> Target:
    target = hosted_setup.hosted_target(selected)
    if not target:
        raise Conflict("Hosted browser sign-in is unavailable for this agent.", code="doorbell_target_unavailable")
    return target


@router.post("/{agent}/sign-ins", status_code=201)
async def start_sign_in(
    agent: str, response: Response, owner: Principal = Depends(current_principal),
) -> DoorbellSignIn:
    response.headers.update(_NO_STORE)
    selected = await service.owner_agent(owner.tenant_id, agent)
    target = _target(selected)
    try:
        return await hosted_setup.start(owner, selected, target, CloudflareBrowser())
    except (BrowserRunError, ValueError) as exc:
        raise hosted_setup.provider_unavailable(exc) from None


@router.post("/{agent}/sign-ins/{setup_id}/save", status_code=204)
async def save_sign_in(agent: str, setup_id: UUID, owner: Principal = Depends(current_principal)) -> Response:
    selected = await service.owner_agent(owner.tenant_id, agent)
    target = _target(selected)
    try:
        await hosted_setup.finish(owner, selected, setup_id, target, CloudflareBrowser())
    except (BrowserRunError, ValueError) as exc:
        raise hosted_setup.provider_unavailable(exc) from None
    return Response(status_code=204, headers=_NO_STORE)


@router.delete("/{agent}/sign-ins/{setup_id}", status_code=204)
async def cancel_sign_in(agent: str, setup_id: UUID, owner: Principal = Depends(current_principal)) -> Response:
    selected = await service.owner_agent(owner.tenant_id, agent)
    try:
        await hosted_setup.cancel(owner, selected, setup_id, CloudflareBrowser())
    except (BrowserRunError, ValueError) as exc:
        raise hosted_setup.provider_unavailable(exc) from None
    return Response(status_code=204, headers=_NO_STORE)


@router.post("/{agent}/test-and-enable", status_code=204)
async def test_and_enable(agent: str, owner: Principal = Depends(current_principal)) -> Response:
    selected = await service.owner_agent(owner.tenant_id, agent)
    await hosted_setup.test_and_enable(owner, selected, _target(selected))
    return Response(status_code=204, headers=_NO_STORE)


@router.delete("/{agent}/session", status_code=204)
async def disconnect(agent: str, owner: Principal = Depends(current_principal)) -> Response:
    selected = await service.owner_agent(owner.tenant_id, agent)
    try:
        browser = CloudflareBrowser()
    except ValueError:
        browser = None
    await hosted_setup.disconnect(owner, selected, browser)
    return Response(status_code=204, headers=_NO_STORE)


@router.get("/{agent}/screenshot")
async def screenshot(agent: str, owner: Principal = Depends(current_principal)) -> Response:
    selected = await service.owner_agent(owner.tenant_id, agent)
    png = await service.screenshot(owner.tenant_id, selected["id"])
    if png is None:
        raise NotFound("No browser failure screenshot is available.")
    return Response(
        png, media_type="image/png", headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    )
