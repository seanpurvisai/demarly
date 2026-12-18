from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, WebSocket
from fastapi.responses import Response

from demarly.auth import Principal, current_principal

from . import proxy, service
from .schemas import ComputerStatus, LiveRequest, LiveView, RenewControl, StartRequest

router = APIRouter(tags=["agent computer"])
Owner = Annotated[Principal, Depends(current_principal)]
BASE = "/managed-agents/{agent_id}/computer"


@router.get(BASE)
async def status(agent_id: UUID, principal: Owner) -> ComputerStatus:
    return await service.status(principal, agent_id)


@router.post(BASE + "/start")
async def start(agent_id: UUID, principal: Owner, body: StartRequest | None = None) -> ComputerStatus:
    return await service.start(principal, agent_id, reconnect=bool(body and body.reconnect))


@router.get(BASE + "/screenshot")
async def screenshot(agent_id: UUID, principal: Owner) -> Response:
    content_type, data = await service.screenshot(principal, agent_id)
    return Response(
        data,
        media_type=content_type,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            # An SVG frame is shown as an image; if opened directly it still runs nothing.
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
        },
    )


@router.post(BASE + "/live")
async def live(agent_id: UUID, principal: Owner, body: LiveRequest | None = None) -> LiveView:
    return await service.live(principal, agent_id, (body or LiveRequest()).policy)


@router.post(BASE + "/control")
async def take_control(agent_id: UUID, principal: Owner) -> ComputerStatus:
    return await service.take_control(principal, agent_id)


@router.post(BASE + "/control/renew")
async def renew_control(agent_id: UUID, body: RenewControl, principal: Owner) -> ComputerStatus:
    return await service.renew_control(principal, agent_id, body.lease_id)


@router.delete(BASE + "/control")
async def hand_back(agent_id: UUID, principal: Owner) -> ComputerStatus:
    return await service.hand_back(principal, agent_id)


# The live screen. Authorized by the sealed capability in the path, not by a session: the
# screen is framed in a sandboxed iframe that carries no credentials.
@router.get("/computer-screen/{token}/{path:path}", include_in_schema=False)
async def screen(token: str, path: str, request: Request) -> Response:
    host = request.headers.get("host", "localhost")
    return await proxy.serve_http(token, path, host=host, query=list(request.query_params.multi_items()))


@router.websocket("/computer-screen/{token}/{path:path}")
async def screen_socket(websocket: WebSocket, token: str, path: str) -> None:
    await proxy.serve_socket(websocket, token, path)
