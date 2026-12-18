import asyncio
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import TypeAdapter, ValidationError

from demarly import db
from demarly.auth import Principal, current_principal
from demarly.client_ip import client_ip
from demarly.errors import NotFound, Unauthorized
from demarly.features.bridge.router import receive
from demarly.features.bridge.runs import frame

from . import mailbox, releases, runs, service, setup_message
from .schemas import HEARTBEAT, LEASE, ONLINE, SCHEMA, CreateLink, Event, Heartbeat, Hello, NudgeAck, Redeem, Release

router = APIRouter(prefix="/vps", tags=["vps"])
root_router = APIRouter(prefix="/releases/vps", tags=["vps"])
_INCOMING = TypeAdapter(Event | Heartbeat | NudgeAck)


@router.post("/links", status_code=201)
async def create(body: CreateLink, response: Response, principal: Principal = Depends(current_principal)) -> dict:
    response.headers["Cache-Control"] = "no-store"
    template = setup_message.prepare(body.release or releases.default_release())
    return setup_message.include(await service.create(principal, body), template)


@router.get("/links")
async def list_links(principal: Principal = Depends(current_principal)) -> dict:
    return {"links": await service.list_links(principal.tenant_id)}


@router.post("/links/{link_id}/repair")
async def repair(
    link_id: UUID,
    response: Response,
    release: Release | None = None,
    principal: Principal = Depends(current_principal),
) -> dict:
    response.headers["Cache-Control"] = "no-store"
    template = setup_message.prepare(release or releases.default_release())
    return setup_message.include(await service.repair(principal.tenant_id, link_id, template), template)


@router.delete("/links/{link_id}/socket", status_code=204)
async def revoke_socket(link_id: UUID, principal: Principal = Depends(current_principal)) -> Response:
    await service.revoke(principal.tenant_id, link_id, retire=False)
    return Response(status_code=204)


@router.delete("/links/{link_id}", status_code=204)
async def revoke_link(link_id: UUID, principal: Principal = Depends(current_principal)) -> Response:
    await service.revoke(principal.tenant_id, link_id, retire=True)
    return Response(status_code=204)


@router.post("/redeem")
async def redeem(body: Redeem, request: Request, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return await service.redeem(body, client_ip(request))


@router.get("/status/{public_id}")
async def status(public_id: str, request: Request, response: Response) -> dict:
    scheme, _, credential = request.headers.get("authorization", "").partition(" ")
    device = await service.authenticate(public_id, credential) if scheme.lower() == "bearer" else None
    if not device:
        raise Unauthorized("VPS connector authorization is unavailable.")
    response.headers["Cache-Control"] = "no-store"
    return await service.socket_status(device)


async def send(socket: WebSocket, message: dict) -> None:
    async with asyncio.timeout(HEARTBEAT):
        await socket.send_json({"schema": SCHEMA, **message})


@router.websocket("/ws/{public_id}")
async def websocket(socket: WebSocket, public_id: str) -> None:
    scheme, _, credential = socket.headers.get("authorization", "").partition(" ")
    device = (
        await service.authenticate(public_id, credential)
        if scheme.lower() == "bearer" and SCHEMA in socket.scope["subprotocols"]
        else None
    )
    if not device:
        await socket.close(code=4401)
        return
    await socket.accept(subprotocol=SCHEMA)
    connection_id = None
    try:
        hello = Hello.model_validate_json(await asyncio.wait_for(receive(socket), timeout=HEARTBEAT))
        if hello.check_only:
            view = await service.socket_status(device)
            await send(
                socket, frame("welcome", agent_id=view["agent_id"], heartbeat_seconds=HEARTBEAT, lease_seconds=LEASE)
            )
            await socket.close()
            return
        connection_id, agent = await service.open_connection(device)
        await send(socket, frame("welcome", agent_id=agent, heartbeat_seconds=HEARTBEAT, lease_seconds=LEASE))
        await stream(socket, device, connection_id, hello.instance_id)
    except WebSocketDisconnect:
        pass
    except Unauthorized:
        await socket.close(code=4401)
    except (ValidationError, ValueError):
        await socket.close(code=4400)
    except TimeoutError:
        await socket.close(code=4408)
    finally:
        if connection_id is not None:
            await service.disconnect(device.tenant_id, device.link_id, connection_id)


async def stream(socket: WebSocket, device: service.Device, connection: UUID, instance: UUID) -> None:
    clock = asyncio.get_running_loop().time
    poll_at = clock()
    deadline = poll_at + ONLINE
    while clock() < deadline:
        incoming = None
        if poll_at > clock():
            try:
                raw = await asyncio.wait_for(receive(socket), timeout=poll_at - clock())
                incoming = _INCOMING.validate_json(raw)
            except TimeoutError:
                pass
        async with db.transaction():
            row = await service.current(device)
            replaced = row["connection_id"] != connection
            outgoing = []
            if not replaced:
                outgoing = await handle(device, row, instance, incoming, poll=clock() >= poll_at)
        if replaced:
            await socket.close(code=4409)
            return
        if isinstance(incoming, Heartbeat):
            deadline = clock() + ONLINE
        if clock() >= poll_at:
            poll_at = clock() + 1
        for message in outgoing:
            await send(socket, message)
    await socket.close(code=4408)


async def handle(device: service.Device, row: dict, instance: UUID, incoming, *, poll: bool) -> list[dict]:
    hermes = row["harness"] == "hermes"
    outgoing = []
    if isinstance(incoming, Heartbeat):
        await db.execute(
            "UPDATE vps_devices SET last_seen_at = now() WHERE tenant_id = $1 AND link_id = $2",
            device.tenant_id,
            device.link_id,
        )
        outgoing.extend(await runs.heartbeat(device, instance, incoming.runs) if hermes else [frame("heartbeat")])
    elif isinstance(incoming, Event) and hermes:
        outgoing.append(await runs.event(device, instance, incoming))
    elif isinstance(incoming, NudgeAck) and not hermes:
        await mailbox.acknowledge(device, row["agent_id"], incoming)
    elif incoming is not None:
        raise ValueError("Frame not supported by this harness.")
    if poll:
        outgoing.extend(
            await runs.poll(device, instance, row["agent_id"])
            if hermes
            else await mailbox.poll(device, row["agent_id"], row["agent_public_id"], row["public_id"])
        )
    return outgoing


@root_router.get("/{version}/{name}")
async def download(version: str, name: str) -> FileResponse:
    """Public download of the connector binary the setup message pins by SHA-256."""
    path = releases.artifact_path(version, name)
    if path is None:
        raise NotFound("No such connector release.")
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=name,
        headers={"Cache-Control": "public, max-age=300"},
    )
