"""The Boat computer provider against `httpx.MockTransport` (no network, no Boat account)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
from uuid import uuid4

import httpx
import pytest

from demarly.auth import Principal
from demarly.features.agent_computer import boat_desktop, service
from demarly.features.agent_computer.boat_desktop import (
    CONTROL_PORT,
    SCREEN_TOOLS_STAGE,
    VIEW_PORT,
    BoatComputerProvider,
    ScreenToolsBundle,
    parse_host_response,
)
from demarly.features.agent_computer.provider import get_computer_provider
from demarly.features.managed_agents import provider as managed_provider
from demarly.features.managed_agents.boat import BoatClient, BoatConfig
from demarly.features.managed_agents.provider import ProviderError

KEY = "boat_test_0123456789abcdefSECRET"
BASE = "https://boat.example/api/v1"
SID = "bx_abc12345"
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


def finished(stdout: str, exit_code: int = 0, **extra) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "ok": True,
            "type": "command.finished",
            "exitCode": exit_code,
            "stdout": stdout,
            "stderr": "",
            "stdoutTruncated": False,
            "timedOut": False,
            **extra,
        },
    )


class Boat:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.commands: list[httpx.Response] = []
        self.hosts: dict[int, httpx.Response] = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix("/api/v1")
        if path == f"/sandboxes/{SID}/commands":
            return self.commands.pop(0)
        if path == f"/sandboxes/{SID}/host":
            return self.hosts[json.loads(request.content)["port"]]
        return httpx.Response(599)


@pytest.fixture(autouse=True)
def no_installs():
    boat_desktop._INSTALLS.clear()
    yield
    boat_desktop._INSTALLS.clear()


def make(boat: Boat, clock: list[float], screen_tools: ScreenToolsBundle | None = None) -> BoatComputerProvider:
    async def no_sleep(_: float) -> None:
        return None

    http = httpx.AsyncClient(transport=httpx.MockTransport(boat.handler))
    client = BoatClient(BoatConfig(api_key=KEY, base_url=BASE), http=http, sleep=no_sleep, clock=lambda: 0.0)
    return BoatComputerProvider(client, screen_tools=screen_tools, clock=lambda: clock[0])


def bundle_file(tmp_path, size: int = 7 * 1024 * 1024) -> tuple[ScreenToolsBundle, bytes]:
    data = os.urandom(size)
    path = tmp_path / "demarly-screen-tools-noble-amd64.tar.gz"
    path.write_bytes(data)
    return ScreenToolsBundle(path=path, sha256=hashlib.sha256(data).hexdigest()), data


def sent(request: httpx.Request) -> dict:
    return json.loads(request.content)


async def finish_install() -> None:
    task = boat_desktop._INSTALLS[SID]
    await asyncio.gather(task, return_exceptions=True)


async def test_ensure_desktop_states():
    boat, clock = Boat(), [1000.0]
    provider = make(boat, clock)
    boat.commands = [finished("running\n"), finished("booting\n"), finished("missing:x11vnc\n", exit_code=3)]
    assert await provider.ensure_desktop(SID) == "running"
    assert await provider.ensure_desktop(SID) == "booting"
    with pytest.raises(ProviderError) as missing:
        await provider.ensure_desktop(SID)
    assert missing.value.code == "desktop_tools_missing"
    first = sent(boat.requests[0])
    # A fixed script, run as root to read the X authority file: nothing from the caller is in it.
    assert "x11vnc" in first["command"] and "-viewonly" in first["command"] and first["stdin"] == ""
    assert first["user"] == "root" and first["command"].startswith("sh -c ")
    assert not boat_desktop._INSTALLS  # no bundle configured: nothing to install


async def test_screenshot_checks_the_image():
    boat, clock = Boat(), [1000.0]
    provider = make(boat, clock)
    boat.commands = [
        finished(base64.b64encode(JPEG).decode()),
        finished(base64.b64encode(b"<svg/>").decode()),
        finished("not base64 !!"),
        finished("", stdoutTruncated=True),
    ]
    shot = await provider.screenshot(SID)
    assert shot.content_type == "image/jpeg" and shot.data == JPEG
    for _ in range(3):
        with pytest.raises(ProviderError):
            await provider.screenshot(SID)


async def test_desktop_state_reports_only_what_the_vm_says():
    boat, clock = Boat(), [1000.0]
    provider = make(boat, clock)
    boat.commands = [finished("running\n"), finished("stopped\n"), finished("booting\n")]
    assert [await provider.desktop_state(SID) for _ in range(3)] == ["running", "stopped", "booting"]
    # A failed or unclear check is an error, never a stopped desktop: the caller must not act on it.
    boat.commands = [finished("", exit_code=1), finished("stopped\n", exit_code=255), finished("garbage")]
    for _ in range(3):
        with pytest.raises(ProviderError) as unknown:
            await provider.desktop_state(SID)
        assert unknown.value.code == "desktop_state_unknown" and unknown.value.retryable
    assert "xdpyinfo" in sent(boat.requests[0])["command"] and sent(boat.requests[0])["user"] == "root"


async def test_live_target_hosts_the_right_port_and_caches_it_across_provider_lookups(monkeypatch):
    boat, clock = Boat(), [1000.0]
    client = make(boat, clock).client
    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "boat")
    monkeypatch.delenv("DEMARLY_COMPUTER_PROVIDER", raising=False)
    monkeypatch.setattr(managed_provider, "_boat_client", client)
    monkeypatch.setattr(managed_provider, "_boat_model_key", "test-model-key")
    tenant = uuid4()
    provider = get_computer_provider("boat", tenant)
    assert isinstance(provider, BoatComputerProvider)
    provider.clock = lambda: clock[0]
    boat.hosts = {
        VIEW_PORT: httpx.Response(200, json={"port": VIEW_PORT, "url": "https://bx-6080.boat.example/?_token=VIEW"}),
        CONTROL_PORT: httpx.Response(
            200, json={"port": CONTROL_PORT, "url": "https://bx-6081.boat.example?_token=CTL"}
        ),
    }
    other_lookup = get_computer_provider("boat", tenant)
    assert other_lookup is not None
    view, same_view = await asyncio.gather(provider.live_target(SID, "view"), other_lookup.live_target(SID, "view"))
    assert view is same_view
    assert (
        view.kind == "upstream" and view.base_url == "https://bx-6080.boat.example" and view.query == {"_token": "VIEW"}
    )
    control = await provider.live_target(SID, "control")
    assert control.base_url == "https://bx-6081.boat.example" and control.query == {"_token": "CTL"}
    await provider.live_target(SID, "view")
    assert len([r for r in boat.requests if r.url.path.endswith("/host")]) == 2  # cached
    clock[0] += 3600
    assert await other_lookup.live_target(SID, "view") is not view
    assert len([r for r in boat.requests if r.url.path.endswith("/host")]) == 3  # expired, asked again
    boat.commands = [finished("running\n")]
    await provider.ensure_desktop(SID)
    await other_lookup.live_target(SID, "view")
    assert len([r for r in boat.requests if r.url.path.endswith("/host")]) == 4  # desktop restart cleared it
    assert all(r.headers["authorization"] == f"Bearer {KEY}" for r in boat.requests)


def test_parse_host_response_rejects_bad_urls():
    for body in (
        {},
        {"url": "http://plain.example/?_token=x"},
        {"url": "https:///nohost"},
        {"url": "https://h.example", "port": 1},
    ):
        with pytest.raises(ProviderError):
            parse_host_response(body, VIEW_PORT, expires_at=0)
    target = parse_host_response({"url": "https://h.example/p/?_token=t&other=1"}, VIEW_PORT, expires_at=5)
    assert target.base_url == "https://h.example/p" and target.query == {"_token": "t"}


async def test_missing_tools_are_installed_from_the_bundle(tmp_path):
    boat, clock = Boat(), [1000.0]
    bundle, data = bundle_file(tmp_path)
    provider = make(boat, clock, bundle)
    chunks = -(-len(data) // (3 * 1024 * 1024))
    boat.commands = [finished("missing:websockify\n", exit_code=3)]
    boat.commands += [finished("") for _ in range(chunks)]
    boat.commands += [finished("Setting up x11vnc ...\ninstalled\n"), finished("running\n")]

    assert await provider.ensure_desktop(SID) == "booting"
    # While the install runs, the screen reports booting without asking the VM again.
    assert await provider.ensure_desktop(SID) == "booting"
    assert await provider.desktop_state(SID) == "booting"
    assert len(boat.requests) == 1
    await finish_install()
    assert await provider.ensure_desktop(SID) == "running"
    assert not boat_desktop._INSTALLS

    bodies = [sent(r) for r in boat.requests]
    assert len(bodies) == 1 + chunks + 2 and all(b["user"] == "root" for b in bodies)
    directory = f"{SCREEN_TOOLS_STAGE}/{bundle.sha256}"
    uploads = bodies[1 : 1 + chunks]
    for index, body in enumerate(uploads):
        assert f"{directory}/{index:04d}" in body["command"]
        assert len(body["stdin"].encode()) < 5 * 1024 * 1024  # Boat's stdin limit
    assert b"".join(base64.b64decode(b["stdin"]) for b in uploads) == data
    install = bodies[1 + chunks]
    assert install["stdin"] == "" and install["timeoutSeconds"] == boat_desktop.INSTALL_TIMEOUT
    assert f"{bundle.sha256}  " in install["command"] and "sha256sum -c" in install["command"]
    assert "flock" in install["command"] and 'sh "$d/x/install.sh"' in install["command"]


async def test_vm_digest_mismatch_fails_then_a_retry_reinstalls(tmp_path):
    boat, clock = Boat(), [1000.0]
    bundle, _ = bundle_file(tmp_path, size=1024)
    provider = make(boat, clock, bundle)
    boat.commands = [finished("missing:x11vnc", 3), finished(""), finished("digest-mismatch\n", exit_code=65)]
    assert await provider.ensure_desktop(SID) == "booting"
    await finish_install()
    with pytest.raises(ProviderError) as bad:
        await provider.ensure_desktop(SID)
    assert bad.value.code == "screen_tools_digest_mismatch" and bad.value.retryable

    # Reconnect: the same chunk paths and the same fixed install script, then the screen starts.
    first = [sent(r)["command"] for r in boat.requests[1:3]]
    boat.commands = [finished("missing:x11vnc", 3), finished(""), finished("installed"), finished("running")]
    assert await provider.ensure_desktop(SID) == "booting"
    await finish_install()
    assert await provider.ensure_desktop(SID) == "running"
    assert [sent(r)["command"] for r in boat.requests[4:6]] == first


async def test_bundle_with_the_wrong_digest_is_never_uploaded(tmp_path):
    boat, clock = Boat(), [1000.0]
    bundle, _ = bundle_file(tmp_path, size=1024)
    provider = make(boat, clock, ScreenToolsBundle(path=bundle.path, sha256="0" * 64))
    boat.commands = [finished("missing:novnc", 3)]
    assert await provider.ensure_desktop(SID) == "booting"
    await finish_install()
    with pytest.raises(ProviderError) as bad:
        await provider.ensure_desktop(SID)
    assert bad.value.code == "invalid_screen_tools"
    assert len(boat.requests) == 1


async def test_tools_still_missing_after_install_is_an_error_not_a_loop(tmp_path):
    boat, clock = Boat(), [1000.0]
    bundle, _ = bundle_file(tmp_path, size=1024)
    provider = make(boat, clock, bundle)
    boat.commands = [finished("missing:x11vnc", 3), finished(""), finished("installed"), finished("missing:x11vnc", 3)]
    assert await provider.ensure_desktop(SID) == "booting"
    await finish_install()
    with pytest.raises(ProviderError) as missing:
        await provider.ensure_desktop(SID)
    assert missing.value.code == "desktop_tools_missing" and not boat_desktop._INSTALLS


async def test_failed_install_and_tools_outside_the_bundle(tmp_path):
    boat, clock = Boat(), [1000.0]
    bundle, _ = bundle_file(tmp_path, size=1024)
    provider = make(boat, clock, bundle)
    boat.commands = [finished("missing:x11vnc", 3), finished(""), finished("E: broken", exit_code=100)]
    assert await provider.ensure_desktop(SID) == "booting"
    await finish_install()
    with pytest.raises(ProviderError) as failed:
        await provider.ensure_desktop(SID)
    assert failed.value.code == "desktop_tools_install_failed"
    # ImageMagick is part of the VM image, not the bundle: no install is attempted.
    boat.commands = [finished("missing:import", 3)]
    with pytest.raises(ProviderError) as missing:
        await provider.ensure_desktop(SID)
    assert missing.value.code == "desktop_tools_missing" and not boat_desktop._INSTALLS


def test_screen_tools_bundle_from_env(tmp_path):
    assert ScreenToolsBundle.from_env({}) is None
    archive = tmp_path / "demarly-screen-tools-noble-amd64.tar.gz"
    archive.write_bytes(b"x")
    digest = hashlib.sha256(b"x").hexdigest()
    (tmp_path / "demarly-screen-tools-noble-amd64.sha256").write_text(f"{digest.upper()}  {archive.name}\n")
    bundle = ScreenToolsBundle.from_env({"DEMARLY_BOAT_SCREEN_TOOLS_DIR": str(tmp_path)})
    assert bundle == ScreenToolsBundle(path=archive, sha256=digest)
    explicit = {"DEMARLY_BOAT_SCREEN_TOOLS_PATH": str(archive), "DEMARLY_BOAT_SCREEN_TOOLS_SHA256": digest}
    assert ScreenToolsBundle.from_env(explicit) == bundle
    with pytest.raises(ValueError):
        ScreenToolsBundle.from_env({**explicit, "DEMARLY_BOAT_SCREEN_TOOLS_SHA256": "nope"})
    (tmp_path / "demarly-screen-tools-other.tar.gz").write_bytes(b"y")
    with pytest.raises(ValueError):
        ScreenToolsBundle.from_env({"DEMARLY_BOAT_SCREEN_TOOLS_DIR": str(tmp_path)})


def test_error_codes_explain_the_screen():
    row = {
        "agent_id": uuid4(),
        "tenant_id": uuid4(),
        "provider": "boat",
        "vm_state": "ready",
        "state": "error",
        "error_code": "desktop_tools_missing",
        "agent_status": "idle",
        "control_holder": "none",
        "control_user_id": None,
        "control_lease_id": None,
        "control_expires_at": None,
        "last_screenshot_at": None,
    }
    principal = Principal(user_id=uuid4(), tenant_id=row["tenant_id"], email="a@example.com")
    shown = service.to_status(row, object(), principal)  # type: ignore[arg-type]
    assert shown.error_code == "desktop_tools_missing" and "screen tools" in shown.message
    other = service.to_status({**row, "error_code": "something_else"}, object(), principal)  # type: ignore[arg-type]
    assert other.message == service.MESSAGES["error"]
