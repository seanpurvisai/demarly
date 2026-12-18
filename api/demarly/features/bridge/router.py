import asyncio
from uuid import UUID

from fastapi import APIRouter, Depends, Response, WebSocket, WebSocketDisconnect
from pydantic import TypeAdapter, ValidationError

from demarly import db
from demarly.auth import Principal, current_principal
from demarly.errors import Unauthorized

from . import runs, service
from .schemas import HEARTBEAT, LEASE, MAX_FRAME, ONLINE, SCHEMA, CreateLink, Enroll, Event, Heartbeat, Hello

router = APIRouter(prefix="/bridge", tags=["bridge"])
_INCOMING = TypeAdapter(Event | Heartbeat)
_POLL_SECONDS = 1


@router.post("/links", status_code=201)
async def create_link(body: CreateLink, response: Response, principal: Principal = Depends(current_principal)) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return await service.create_link(principal, body.label)


@router.get("/links")
async def list_links(principal: Principal = Depends(current_principal)) -> dict:
    return {"links": await service.list_links(principal.tenant_id)}


@router.delete("/links/{link_id}", status_code=204)
async def revoke_link(link_id: UUID, principal: Principal = Depends(current_principal)) -> Response:
    await service.revoke(principal.tenant_id, link_id)
    return Response(status_code=204)


@router.post("/enroll")
async def enroll(body: Enroll, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return await service.enroll(body.code)


async def receive(socket: WebSocket) -> str:
    message = await socket.receive()
    if message["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(message.get("code", 1000))
    text = message.get("text")
    if text is None or len(text.encode("utf-8")) > MAX_FRAME:
        raise ValueError("Invalid frame.")
    return text


async def send(socket: WebSocket, message: dict) -> None:
    async with asyncio.timeout(HEARTBEAT):
        await socket.send_json({"schema": SCHEMA, **message})


@router.websocket("/ws/{link_public_id}")
async def websocket(socket: WebSocket, link_public_id: str) -> None:
    scheme, _, credential = socket.headers.get("authorization", "").partition(" ")
    device = (
        await service.authenticate(link_public_id, credential)
        if scheme.lower() == "bearer" and SCHEMA in socket.scope["subprotocols"]
        else None
    )
    if device is None:
        await socket.close(code=4401)
        return

    await socket.accept(subprotocol=SCHEMA)
    connection_id = None
    try:
        hello = Hello.model_validate_json(await asyncio.wait_for(receive(socket), timeout=HEARTBEAT))
        connection_id = await service.open_connection(device, hello)
        await send(socket, runs.frame("welcome", heartbeat_seconds=HEARTBEAT, lease_seconds=LEASE))
        await stream(socket, device, connection_id, hello)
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


async def stream(socket: WebSocket, device: service.Device, connection_id: UUID, hello: Hello) -> None:
    clock = asyncio.get_running_loop().time
    next_poll = clock()
    heartbeat_deadline = clock() + ONLINE
    while clock() < heartbeat_deadline:
        incoming = None
        if clock() < next_poll:
            try:
                incoming = _INCOMING.validate_json(
                    await asyncio.wait_for(receive(socket), timeout=max(0, next_poll - clock())),
                )
            except TimeoutError:
                pass
        async with db.transaction():
            current = await service.locked_device(device)
            if current is None or current["status"] != "active":
                await socket.close(code=4401)
                return
            if current["connection_id"] != connection_id:
                await socket.close(code=4409)
                return
            outgoing = []
            if isinstance(incoming, Heartbeat):
                await service.touch(device)
                heartbeat_deadline = clock() + ONLINE
                await runs.heartbeat(device, hello.instance_id, incoming.runs)
                outgoing.append(runs.frame("heartbeat"))
                outgoing.extend(await runs.unavailable_runs(device, hello.instance_id, incoming.runs))
            elif isinstance(incoming, Event):
                outgoing.append(await runs.handle_event(device, hello.instance_id, incoming))
            if clock() >= next_poll:
                outgoing.extend(await runs.poll(device, hello))
                next_poll = clock() + _POLL_SECONDS
        for message in outgoing:
            await send(socket, message)
    await socket.close(code=4408)
