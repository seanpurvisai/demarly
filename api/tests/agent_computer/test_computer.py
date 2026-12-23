"""The computer of a managed agent against real Postgres and the local fake providers."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import replace
from uuid import UUID, uuid4

import httpx
import pytest
from starlette.websockets import WebSocket, WebSocketDisconnect
from websockets.asyncio.server import serve

from demarly.errors import ApiError, NotFound
from demarly.features.agent_computer import proxy, service
from demarly.features.agent_computer.capability import issue, open_capability, seal
from demarly.features.agent_computer.provider import LiveTarget

BASE = "/api/managed-agents"


async def make_agent(client, drain_jobs, monkeypatch, name: str = "Research") -> UUID:
    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    monkeypatch.delenv("DEMARLY_COMPUTER_PROVIDER", raising=False)
    response = await client.post(
        BASE,
        headers={"Idempotency-Key": f"create-{name}"},
        json={"name": name, "model_id": "demo-grok", "color": "lime"},
    )
    assert response.status_code == 202, response.text
    await drain_jobs()
    agent = UUID(response.json()["agent_id"])
    assert (await client.get(f"/api/agents/{agent}")).json()["managed"]["state"] == "ready"
    return agent


async def eventually(check, timeout: float = 5.0) -> None:
    """Poll a predicate instead of sleeping a fixed time: the suite runs under load."""
    deadline = time.monotonic() + timeout
    while True:
        result = check()
        if asyncio.iscoroutine(result):
            result = await result
        if result:
            return
        assert time.monotonic() < deadline, "condition not met in time"
        await asyncio.sleep(0.02)


def token_of(path: str) -> str:
    return path.split("/")[2]


class FakeSocket:
    """Enough of a Starlette WebSocket for the proxy loops."""

    def __init__(self) -> None:
        self.sent: list[str | bytes] = []
        self.incoming: asyncio.Queue = asyncio.Queue()

    async def send_text(self, data: str) -> None:
        self.sent.append(data)

    async def send_bytes(self, data: bytes) -> None:
        self.sent.append(data)

    async def receive_text(self) -> str:
        item = await self.incoming.get()
        if item is None:
            raise WebSocketDisconnect(1000)
        return item

    async def receive(self) -> dict:
        item = await self.incoming.get()
        if item is None:
            return {"type": "websocket.disconnect", "code": 1000}
        return {"type": "websocket.receive", "bytes": item} if isinstance(item, bytes) else {"text": item}

    def frames(self) -> list[dict]:
        return [json.loads(m) for m in self.sent if isinstance(m, str)]


async def test_screen_view_control_and_revocation(client, db, tenant, principal, monkeypatch, drain_jobs):
    agent = await make_agent(client, drain_jobs, monkeypatch)
    path = f"{BASE}/{agent}/computer"

    first = (await client.get(path)).json()
    assert first["state"] == "stopped" and first["vm_state"] == "ready" and first["provider"] == "fake"
    assert first["control"] == {"holder": "none", "lease_id": None, "expires_at": None}
    assert (await client.get(path + "/screenshot")).status_code == 409

    started = (await client.post(path + "/start")).json()
    assert started["state"] == "running" and started["screen_available"] and started["can_take_control"]

    shot = await client.get(path + "/screenshot")
    assert shot.status_code == 200 and shot.headers["content-type"].startswith("image/svg+xml")
    assert b"<script" not in shot.content and "sandbox" in shot.headers["content-security-policy"]

    view = (await client.post(path + "/live", json={"policy": "view"})).json()
    assert view["policy"] == "view" and view["path"].startswith("/computer-screen/")
    assert "fake" not in view["path"] and "sqlite" not in view["path"]
    page = await client.get("/api" + view["path"])
    assert page.status_code == 200 and "WebSocket" in page.text
    assert "frame-ancestors" in page.headers["content-security-policy"]
    assert page.headers["cache-control"].startswith("no-store")
    # Dot segments the client normalises away land outside the capability route (a slash
    # redirect or 404); anything that reaches the proxy with a bad path is refused.
    for bad in ["../x", "x/../../y", "vnc.html", "%2e%2e/x"]:
        refused = await client.get(f"/api/computer-screen/{token_of(view['path'])}/{bad}")
        assert refused.status_code in (307, 403, 404), bad
        assert "WebSocket" not in refused.text
    assert (await client.get("/api/computer-screen/not-a-capability/")).status_code == 403

    # Control needs a lease; the live view rejects input without one.
    assert (await client.post(path + "/live", json={"policy": "control"})).status_code == 403
    view_session = await service.authorize_screen(open_capability(token_of(view["path"])), opening=True)
    assert view_session is not None and not view_session.interactive
    sock = FakeSocket()
    task = asyncio.create_task(proxy.serve_fake_socket(sock, view_session, revalidate=0.05, frame_interval=0.01))
    await sock.incoming.put(json.dumps({"type": "key", "key": "z"}))
    await eventually(lambda: sock.frames() and sock.incoming.empty())
    await asyncio.sleep(0.05)
    await sock.incoming.put(None)
    assert await task == "client"
    assert sock.frames()[0]["type"] == "frame" and sock.frames()[0]["interactive"] is False
    assert "(empty note)" in (await client.get(path + "/screenshot")).text  # view-only input was dropped

    taken = (await client.post(path + "/control")).json()
    assert taken["control"]["holder"] == "you" and taken["control"]["lease_id"]
    lease = taken["control"]["lease_id"]
    again = (await client.post(path + "/control")).json()
    assert again["control"]["lease_id"] == lease  # taking control twice renews the same lease
    renewed = await client.post(path + "/control/renew", json={"lease_id": lease})
    assert renewed.status_code == 200
    assert (await client.post(path + "/control/renew", json={"lease_id": str(uuid4())})).status_code == 409

    control = (await client.post(path + "/live", json={"policy": "control"})).json()
    session = await service.authorize_screen(open_capability(token_of(control["path"])), opening=True)
    assert session is not None and session.interactive
    sock = FakeSocket()
    task = asyncio.create_task(proxy.serve_fake_socket(sock, session, revalidate=0.05, frame_interval=0.01))
    for key in ["h", "i", "Enter", "!"]:
        await sock.incoming.put(json.dumps({"type": "key", "key": key}))
    await sock.incoming.put(json.dumps({"type": "click", "x": 100, "y": 120}))
    await sock.incoming.put("not json")

    async def typed() -> bool:
        shot = (await client.get(path + "/screenshot")).text
        return ">hi<" in shot and ">!<" in shot and "Clicks: 1" in shot

    await eventually(typed)
    await eventually(lambda: any(f.get("interactive") for f in sock.frames()))

    # Hand back: the open control socket is revoked and its capability stops authorizing.
    handed = (await client.delete(path + "/control")).json()
    assert handed["control"]["holder"] == "none"
    assert await asyncio.wait_for(task, 2) == "revoked"
    assert sock.frames()[-1] == {"type": "revoked"}
    assert await service.authorize_screen(session.cap, opening=False) is None
    assert (await client.get("/api" + control["path"])).status_code == 403

    # Reconnect bumps the screen generation: the old view capability is revoked too.
    assert await service.authorize_screen(view_session.cap, opening=False) is not None
    assert (await client.post(path + "/start", json={"reconnect": True})).json()["state"] == "running"
    assert await service.authorize_screen(view_session.cap, opening=False) is None
    fresh = (await client.post(path + "/live", json={"policy": "view"})).json()
    assert (await client.get("/api" + fresh["path"])).status_code == 200

    actions = await db.fetch(
        "SELECT action FROM activity_log WHERE tenant_id=$1 AND action LIKE 'agent_computer.%' ORDER BY seq", tenant
    )
    assert [r["action"] for r in actions] == [
        "agent_computer.start",
        "agent_computer.take_control",
        "agent_computer.hand_back",
        "agent_computer.reconnect",
    ]
    assert await service.user_holds_control(tenant, agent) is False


async def test_capability_expiry_and_tampering(client, tenant, principal, monkeypatch, drain_jobs):
    agent = await make_agent(client, drain_jobs, monkeypatch)
    await client.post(f"{BASE}/{agent}/computer/start")
    generation = 1 + 1  # the first start bumped it
    expired = issue(tenant, agent, "view", generation, None, now=time.time() - 3600)
    assert await service.authorize_screen(expired, opening=False) is not None  # an open socket may outlive it
    assert await service.authorize_screen(expired, opening=True) is None
    assert (await client.get(f"/api/computer-screen/{seal(expired)}/")).status_code == 403
    token = seal(issue(tenant, agent, "view", generation, None))
    assert (await client.get(f"/api/computer-screen/{token}/")).status_code == 200
    tampered = token[:-6] + ("A" if token[-6] != "A" else "B") + token[-5:]
    assert open_capability(tampered) is None
    assert (await client.get(f"/api/computer-screen/{tampered}/")).status_code == 403
    with pytest.raises(ValueError):
        issue(tenant, agent, "control", generation, None)


async def test_other_tenant_cannot_see_or_drive(client, tenant, other_tenant, principal, monkeypatch, drain_jobs):
    agent = await make_agent(client, drain_jobs, monkeypatch)
    path = f"{BASE}/{agent}/computer"
    await client.post(path + "/start")
    lease = (await client.post(path + "/control")).json()["control"]["lease_id"]

    foreign = replace(principal, tenant_id=other_tenant)
    for call in (
        service.status(foreign, agent),
        service.start(foreign, agent),
        service.screenshot(foreign, agent),
        service.live(foreign, agent, "view"),
        service.take_control(foreign, agent),
        service.renew_control(foreign, agent, UUID(lease)),
        service.hand_back(foreign, agent),
    ):
        with pytest.raises(NotFound):
            await call
    # A capability naming the other tenant (as if minted for it) opens nothing.
    for policy, held in (("view", None), ("control", UUID(lease))):
        cap = issue(other_tenant, agent, policy, 2, held)
        assert await service.authorize_screen(cap, opening=True) is None
        assert (await client.get(f"/api/computer-screen/{seal(cap)}/")).status_code == 403
    # Our own lease is untouched by the attempts.
    assert (await client.get(path)).json()["control"]["lease_id"] == lease


async def test_take_control_refused_while_working(client, db, tenant, monkeypatch, drain_jobs):
    agent = await make_agent(client, drain_jobs, monkeypatch)
    path = f"{BASE}/{agent}/computer"
    await client.post(path + "/start")
    await db.execute("UPDATE agents SET status='working' WHERE tenant_id=$1 AND id=$2", tenant, agent)
    status = (await client.get(path)).json()
    assert status["agent_working"] and not status["can_take_control"]
    refused = await client.post(path + "/control")
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "computer_agent_working"
    await db.execute("UPDATE agents SET status='ready' WHERE tenant_id=$1 AND id=$2", tenant, agent)
    assert (await client.post(path + "/control")).status_code == 200
    assert await service.user_holds_control(tenant, agent) is True
    # An expired lease counts as free.
    await db.execute(
        "UPDATE agent_computers SET control_expires_at = now() - interval '1 second' WHERE tenant_id=$1", tenant
    )
    assert (await client.get(path)).json()["control"]["holder"] == "none"
    assert await service.user_holds_control(tenant, agent) is False


async def test_start_wakes_a_stopped_computer(client, monkeypatch, drain_jobs):
    agent = await make_agent(client, drain_jobs, monkeypatch)
    path = f"{BASE}/{agent}/computer"
    await client.post(path + "/start")
    view = (await client.post(path + "/live")).json()
    assert (await client.post(f"{BASE}/{agent}/stop")).status_code == 202
    await drain_jobs()
    stopped = (await client.get(path)).json()
    assert stopped["state"] == "stopped" and stopped["vm_state"] == "stopped"
    assert (await client.get("/api" + view["path"])).status_code == 403  # VM stop revokes views
    booting = (await client.post(path + "/start")).json()
    assert booting["state"] == "booting"
    await drain_jobs()
    assert (await client.get(path)).json()["state"] == "running"


async def test_unavailable_without_provider(client, monkeypatch, drain_jobs):
    agent = await make_agent(client, drain_jobs, monkeypatch)
    path = f"{BASE}/{agent}/computer"
    monkeypatch.setenv("DEMARLY_COMPUTER_PROVIDER", "off")
    status = (await client.get(path)).json()
    assert status["state"] == "unavailable" and status["provider"] is None
    assert (await client.post(path + "/start")).status_code == 503
    assert (await client.get(f"{BASE}/{uuid4()}/computer")).status_code == 404


async def test_connector_agent_has_no_computer(client):
    created = await client.post("/api/agents", json={"name": "Mailbox one", "adapter_type": "mailbox"})
    assert created.status_code in (200, 201), created.text
    assert (await client.get(f"{BASE}/{created.json()['id']}/computer")).status_code == 404


async def test_provider_error_is_not_leaked(client, monkeypatch, drain_jobs):
    from demarly.features.agent_computer.provider import FakeComputerProvider, ProviderError

    agent = await make_agent(client, drain_jobs, monkeypatch)
    path = f"{BASE}/{agent}/computer"
    await client.post(path + "/start")

    async def broken(self, sandbox_id):
        raise ProviderError("boom", "secret upstream detail https://raw.example/?_token=abc")

    monkeypatch.setattr(FakeComputerProvider, "screenshot", broken)
    response = await client.get(path + "/screenshot")
    assert response.status_code == 502 and "raw.example" not in response.text
    assert isinstance(ApiError("x"), Exception)


def test_safe_path():
    assert proxy.safe_path("") == ""
    assert proxy.safe_path("app/ui.js") == "app/ui.js"
    for bad in ["../a", "a/./b", "/etc/passwd", "a//b/../c", "http://x", "a?b", "a%2fb", "a\\b"]:
        assert proxy.safe_path(bad) is None, bad


async def test_proxy_frames_survive_client_disconnect(client, monkeypatch, drain_jobs):
    # A client that leaves ends the loop as "client" without touching the lease.
    agent = await make_agent(client, drain_jobs, monkeypatch)
    path = f"{BASE}/{agent}/computer"
    await client.post(path + "/start")
    view = (await client.post(path + "/live")).json()
    session = await service.authorize_screen(open_capability(token_of(view["path"])), opening=True)
    sock = FakeSocket()
    await sock.incoming.put(None)
    assert await proxy.serve_fake_socket(sock, session, revalidate=1, frame_interval=0.01) == "client"


class UpstreamDesktop:
    def __init__(self, **targets):
        self.targets = targets

    async def live_target(self, _sandbox, policy):
        return self.targets[policy]


@pytest.mark.parametrize("expired_status", [401, 302])
async def test_upstream_http_port_cookie_and_module_cors(client, monkeypatch, drain_jobs, expired_status):
    agent = await make_agent(client, drain_jobs, monkeypatch)
    path = f"{BASE}/{agent}/computer"
    await client.post(path + "/start")
    view = (await client.post(path + "/live")).json()
    await client.post(path + "/control")
    control = (await client.post(path + "/live", json={"policy": "control"})).json()
    desktop = UpstreamDesktop(**{
        policy: LiveTarget("upstream", f"https://{policy}.boat.example", {"_token": f"{policy}-token"})
        for policy in ("view", "control")
    })
    monkeypatch.setattr(service, "_provider", lambda _row: desktop)

    calls = []
    version, force_failure = 1, False

    def upstream(request: httpx.Request) -> httpx.Response:
        assert request.url.host in ("view.boat.example", "control.boat.example")
        policy = request.url.host.split(".")[0]
        token = request.url.params.get("_token")
        cookie = request.headers.get("cookie")
        calls.append((policy, token, cookie))
        current = f"_port_auth={policy}-{version}"
        if token is not None:
            assert token == f"{policy}-token" and cookie is None
            return httpx.Response(302, headers={
                "Location": request.url.path,
                "Set-Cookie": f"{current}; Path=/; Max-Age=604800; HttpOnly; Secure; SameSite=None; Partitioned",
            })
        if cookie != current or force_failure:
            return httpx.Response(
                expired_status, headers={"Location": "https://unrelated.example/login"}, text="private upstream error"
            )
        return httpx.Response(200, headers={
            "Content-Type": "text/javascript", "Set-Cookie": "unrelated=secret"
        }, text="export default 1")

    fetch_module = proxy._fetch_module
    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream), follow_redirects=True) as http:
        http.cookies.set("unrelated", "secret", domain="boat.example")

        async def fetch(_client, target, url):
            return await fetch_module(http, target, url)

        monkeypatch.setattr(proxy, "_fetch_module", fetch)
        view_path, control_path = "/api" + view["path"], "/api" + control["path"]
        response = await client.get(view_path + "core/rfb.js?_token=evil", headers={"Origin": "null"})
        assert response.status_code == 200 and response.text == "export default 1"
        assert response.headers["access-control-allow-origin"] == "*"
        assert response.headers["content-type"] == "text/javascript"
        assert "sandbox allow-scripts" in response.headers["content-security-policy"]
        assert "set-cookie" not in response.headers and "location" not in response.headers

        assert (await client.get(view_path + "vendor/pako.js")).status_code == 200
        assert (await client.get(control_path + "core/rfb.js")).status_code == 200
        assert calls == [
            ("view", "view-token", None), ("view", None, "_port_auth=view-1"),
            ("view", None, "_port_auth=view-1"),
            ("control", "control-token", None), ("control", None, "_port_auth=control-1"),
        ]

        version = 2
        assert (await client.get(view_path + "core/rfb.js")).status_code == 200
        assert calls[-3:] == [
            ("view", None, "_port_auth=view-1"), ("view", "view-token", None), ("view", None, "_port_auth=view-2")
        ]

        force_failure = True
        start = len(calls)
        response = await client.get(view_path + "core/rfb.js")
        assert response.status_code == 502 and not response.content
        assert "location" not in response.headers and "set-cookie" not in response.headers
        assert len(calls) - start == 3
        for bad in ("vnc.html", "app/ui.js", "etc/passwd"):
            assert (await client.get(view_path + bad)).status_code == 403

    page = await client.get(view_path)
    assert page.status_code == 200 and 'await import("./core/rfb.js")' in page.text
    assert 'new URL("websockify", location.href)' in page.text
    assert 'location.protocol === "https:" ? "wss:" : "ws:"' in page.text
    assert 'wsProtocols: ["binary"]' in page.text
    assert "const interactive = false" in page.text
    assert "boat.example" not in page.text and "view-token" not in page.text
    assert "const interactive = true" in (await client.get(control_path)).text
    csp = page.headers["content-security-policy"]
    assert "sandbox allow-scripts" in csp and "allow-same-origin" not in csp


async def test_upstream_socket_protocol_binary_frames_and_revocation(client, monkeypatch, drain_jobs):
    agent = await make_agent(client, drain_jobs, monkeypatch)
    path = f"{BASE}/{agent}/computer"
    await client.post(path + "/start")
    await client.post(path + "/control")
    control = (await client.post(path + "/live", json={"policy": "control"})).json()
    incoming: asyncio.Queue = asyncio.Queue()
    outgoing: asyncio.Queue = asyncio.Queue()
    sock = WebSocket(
        {"type": "websocket", "subprotocols": ["binary"], "headers": [(b"origin", b"null")]}, incoming.get, outgoing.put
    )
    received: asyncio.Queue = asyncio.Queue()

    async def upstream(connection):
        await received.put((connection.subprotocol, connection.request.path, connection.request.headers["Origin"]))
        await connection.send(b"RFB 003.008\n")
        await received.put(await connection.recv())
        await connection.wait_closed()

    async with serve(upstream, "127.0.0.1", 0, subprotocols=["binary"]) as server:
        port = server.sockets[0].getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        desktop = UpstreamDesktop(control=LiveTarget("upstream", origin, {"_token": "provider-token"}))
        monkeypatch.setattr(service, "_provider", lambda _row: desktop)
        await incoming.put({"type": "websocket.connect"})
        task = asyncio.create_task(proxy.serve_socket(sock, token_of(control["path"]), "websockify"))
        try:
            accepted = await asyncio.wait_for(outgoing.get(), 3)
            assert accepted["type"] == "websocket.accept" and accepted["subprotocol"] == "binary"
            assert await asyncio.wait_for(received.get(), 3) == ("binary", "/websockify?_token=provider-token", origin)
            assert await asyncio.wait_for(outgoing.get(), 3) == {"type": "websocket.send", "bytes": b"RFB 003.008\n"}
            await incoming.put({"type": "websocket.receive", "bytes": b"\x05pointer"})
            assert await asyncio.wait_for(received.get(), 3) == b"\x05pointer"

            await client.delete(path + "/control")
            closed = await asyncio.wait_for(outgoing.get(), 5)
            assert closed["type"] == "websocket.close" and closed["code"] == proxy.CLOSE_REVOKED
            await asyncio.wait_for(task, 3)
        finally:
            if not task.done():
                await incoming.put({"type": "websocket.disconnect", "code": 1000})
                await asyncio.wait_for(task, 5)
    assert proxy.upstream_socket_url("https://h.example/base", "websockify", {"_token": "t"}) == (
        "wss://h.example/base/websockify?_token=t"
    )


async def _computer(db, tenant, agent) -> dict:
    return dict(await db.fetchrow("SELECT * FROM agent_computers WHERE tenant_id=$1 AND agent_id=$2", tenant, agent))


async def _controlled(client, agent) -> tuple[str, str, dict]:
    """A running screen held by the owner: its API path, the lease id and a control live view."""
    path = f"{BASE}/{agent}/computer"
    assert (await client.post(path + "/start")).json()["state"] == "running"
    lease = (await client.post(path + "/control")).json()["control"]["lease_id"]
    control = (await client.post(path + "/live", json={"policy": "control"})).json()
    return path, lease, control


@pytest.mark.parametrize("action", ["stop", "restart"])
async def test_vm_transition_revokes_control_without_a_status_poll(
    client, db, tenant, monkeypatch, drain_jobs, action
):
    agent = await make_agent(client, drain_jobs, monkeypatch)
    path, lease, control = await _controlled(client, agent)
    before = await _computer(db, tenant, agent)
    assert (await client.post(f"{BASE}/{agent}/{action}")).status_code == 202
    await drain_jobs()
    # No screen reads between the VM operation and starting the next desktop.
    assert await service.user_holds_control(tenant, agent) is False
    assert (await _computer(db, tenant, agent))["screen_generation"] > before["screen_generation"]
    await client.post(path + "/start")
    await drain_jobs()
    status = (await client.get(path)).json()
    assert status["state"] == "running" and status["control"]["holder"] == "none"
    assert (await client.get("/api" + control["path"])).status_code == 403
    renew = await client.post(path + "/control/renew", json={"lease_id": lease})
    assert renew.status_code == 409 and renew.json()["error"]["code"] == "computer_control_ended"


async def test_a_stopped_desktop_ends_control_and_frees_dispatch(client, db, tenant, monkeypatch, drain_jobs):
    # Boat reports a dead screen as a failed screenshot; the service asks the VM before acting.
    from demarly.features.agent_computer.provider import FakeComputerProvider, ProviderError

    agent = await make_agent(client, drain_jobs, monkeypatch)
    path, lease, control = await _controlled(client, agent)
    before = await _computer(db, tenant, agent)
    probes = []

    async def failed(self, sandbox_id):
        raise ProviderError("screenshot_failed", "the VM did not return an image")

    async def stopped(self, sandbox_id):
        probes.append(sandbox_id)
        return "stopped"

    monkeypatch.setattr(FakeComputerProvider, "screenshot", failed)
    monkeypatch.setattr(FakeComputerProvider, "desktop_state", stopped)
    refused = await client.get(path + "/screenshot")
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "computer_not_running"
    assert len(probes) == 1  # asked the VM once

    after = await _computer(db, tenant, agent)
    assert after["state"] == "stopped" and after["screen_generation"] == before["screen_generation"] + 1
    assert after["control_holder"] == "none" and after["control_lease_id"] is None
    assert await service.user_holds_control(tenant, agent) is False
    async with db.transaction():
        assert await service.lock_user_control(tenant, agent) is False  # a held handoff may start now
    renew = await client.post(path + "/control/renew", json={"lease_id": lease})
    assert renew.status_code == 409 and renew.json()["error"]["code"] == "computer_control_ended"
    assert await service.authorize_screen(open_capability(token_of(control["path"])), opening=False) is None
    status = (await client.get(path)).json()
    assert status["state"] == "stopped" and status["control"]["holder"] == "none"


@pytest.mark.parametrize("probe", ["raises", "running", "booting", "not_asked"])
async def test_an_unclear_screenshot_failure_keeps_the_screen_and_lease(
    client, db, tenant, monkeypatch, drain_jobs, probe
):
    from demarly.features.agent_computer.provider import FakeComputerProvider, ProviderError

    agent = await make_agent(client, drain_jobs, monkeypatch)
    path, lease, control = await _controlled(client, agent)
    before = await _computer(db, tenant, agent)
    asked = []

    async def failed(self, sandbox_id):
        raise ProviderError("timeout" if probe == "not_asked" else "screenshot_failed", "transient")

    async def state(self, sandbox_id):
        asked.append(probe)
        if probe == "raises":
            raise ProviderError("desktop_state_unknown", "the VM did not report the screen state")
        return probe

    monkeypatch.setattr(FakeComputerProvider, "screenshot", failed)
    monkeypatch.setattr(FakeComputerProvider, "desktop_state", state)
    response = await client.get(path + "/screenshot")
    assert response.status_code == 502 and response.json()["error"]["code"] == "computer_provider_error"
    assert asked == ([] if probe == "not_asked" else [probe])
    after = await _computer(db, tenant, agent)
    assert after["state"] == "running" and after["screen_generation"] == before["screen_generation"]
    assert after["control_lease_id"] == before["control_lease_id"] == UUID(lease)
    assert await service.user_holds_control(tenant, agent) is True
    assert (await client.post(path + "/control/renew", json={"lease_id": lease})).status_code == 200
    assert await service.authorize_screen(open_capability(token_of(control["path"])), opening=False) is not None


@pytest.mark.parametrize("reconnect", [True, False])
async def test_a_late_stopped_report_never_ends_a_newer_session(
    client, db, tenant, principal, monkeypatch, drain_jobs, reconnect
):
    # Reconnect creates a new generation. A plain start can reuse the current one.
    from demarly.features.agent_computer.provider import FakeComputerProvider, ProviderError

    agent = await make_agent(client, drain_jobs, monkeypatch)
    path, _, _ = await _controlled(client, agent)
    await client.delete(path + "/control")
    real_screenshot = FakeComputerProvider.screenshot

    async def slow_failure(self, sandbox_id):
        await service.start(principal, agent, reconnect=reconnect)
        await service.take_control(principal, agent)
        raise ProviderError("screenshot_failed", "the VM did not return an image")

    async def stopped(self, sandbox_id):
        return "stopped"

    monkeypatch.setattr(FakeComputerProvider, "screenshot", slow_failure)
    monkeypatch.setattr(FakeComputerProvider, "desktop_state", stopped)
    late = await client.get(path + "/screenshot")
    assert late.status_code == 502 and late.json()["error"]["code"] == "computer_provider_error"
    new = await _computer(db, tenant, agent)
    assert new["state"] == "running" and new["control_holder"] == "user"
    assert await service.user_holds_control(tenant, agent) is True
    monkeypatch.setattr(FakeComputerProvider, "screenshot", real_screenshot)
    assert (await client.get(path + "/screenshot")).status_code == 200
    renewed = await client.post(path + "/control/renew", json={"lease_id": str(new["control_lease_id"])})
    assert renewed.status_code == 200


async def test_renewal_is_refused_once_the_screen_is_not_running(
    client, db, tenant, principal, monkeypatch, drain_jobs
):
    agent = await make_agent(client, drain_jobs, monkeypatch)
    path, lease, _ = await _controlled(client, agent)
    # A screen marked stopped with its lease left in place (as an older build's screenshot path did).
    await db.execute("UPDATE agent_computers SET state='stopped' WHERE tenant_id=$1 AND agent_id=$2", tenant, agent)
    with pytest.raises(ApiError) as ended:
        await service.renew_control(principal, agent, UUID(lease))
    assert ended.value.code == "computer_control_ended"
    # Refusing a renewal does not itself clear anything ...
    assert (await _computer(db, tenant, agent))["control_lease_id"] == UUID(lease)
    # ... but reading the status of a stopped screen drops the stale lease, so dispatch is free.
    assert (await client.get(path)).json()["control"]["holder"] == "none"
    assert await service.user_holds_control(tenant, agent) is False

    # A VM that stopped under a running screen: renewal is refused before any status poll.
    assert (await client.post(path + "/start")).json()["state"] == "running"
    lease = (await client.post(path + "/control")).json()["control"]["lease_id"]
    await db.execute("UPDATE managed_agents SET state='stopped' WHERE tenant_id=$1 AND agent_id=$2", tenant, agent)
    renew = await client.post(path + "/control/renew", json={"lease_id": lease})
    assert renew.status_code == 409 and renew.json()["error"]["code"] == "computer_control_ended"
    assert (await client.get(path)).json()["control"]["holder"] == "none"
    assert await service.user_holds_control(tenant, agent) is False


@pytest.mark.parametrize("action", ["stop", "restart"])
@pytest.mark.parametrize("reconnect", [False, True])
async def test_a_late_desktop_start_never_overwrites_a_newer_screen(
    client, db, tenant, monkeypatch, drain_jobs, action, reconnect
):
    from demarly.features.agent_computer.provider import FakeComputerProvider

    agent = await make_agent(client, drain_jobs, monkeypatch)
    path = f"{BASE}/{agent}/computer"
    if reconnect:
        await client.post(path + "/start")
    else:
        await client.get(path)
    before = await _computer(db, tenant, agent)
    assert before["state"] == ("running" if reconnect else "stopped")
    real_ensure = FakeComputerProvider.ensure_desktop

    async def slow_start(self, sandbox_id):
        result = await real_ensure(self, sandbox_id)
        # Finish the VM operation before the old desktop response arrives.
        assert (await client.post(f"{BASE}/{agent}/{action}")).status_code == 202
        await drain_jobs()
        return result

    monkeypatch.setattr(FakeComputerProvider, "ensure_desktop", slow_start)
    response = await client.post(path + "/start", json={"reconnect": reconnect})
    assert response.status_code == 200
    after = await _computer(db, tenant, agent)
    assert after["state"] == "stopped" and after["screen_generation"] == before["screen_generation"] + 1


async def test_status_polls_share_one_desktop_start(client, db, tenant, principal, monkeypatch, drain_jobs):
    from demarly.features.agent_computer.provider import FakeComputerProvider

    agent = await make_agent(client, drain_jobs, monkeypatch)
    await service.status(principal, agent)
    await db.execute("UPDATE agent_computers SET state='booting' WHERE tenant_id=$1 AND agent_id=$2", tenant, agent)
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def start_desktop(self, sandbox_id):
        calls.append(sandbox_id)
        entered.set()
        await release.wait()
        return "running"

    monkeypatch.setattr(FakeComputerProvider, "ensure_desktop", start_desktop)
    first = asyncio.create_task(service.status(principal, agent))
    try:
        async with asyncio.timeout(10):
            await entered.wait()
            assert (await service.status(principal, agent)).state == "booting"
    finally:
        release.set()
        finished = await first
    assert finished.state == "running" and len(calls) == 1
