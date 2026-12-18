"""`ComputerProvider` on Boat. Unverified against a live Boat account (tests use a mocked transport).

Managed agent VMs run with ``inbound: boat-only``, which turns Boat's own desktop streaming off
(https://docs.boat.dev/network-policy/inbound). Like Rakazo's Boat adapter, this provider instead
runs its own screen transports on the VM's existing desktop (``DISPLAY=:0``) and publishes them
from outside the VM with ``POST /sandboxes/{id}/host``, which ``boat-only`` still allows:

* port 6080: noVNC/websockify in front of a **view-only** x11vnc (input is dropped by the VNC server);
* port 6081: noVNC/websockify in front of an interactive x11vnc, used only under a control lease.

The token-gated URLs Boat returns stay in the API process. The browser only ever sees Demarly's
capability path, and the proxy does the port authentication upstream. Every command is a fixed script: no
model, page or user text is interpolated into it. Commands run as root, which can read the X
server's authority file (taken from the X server's ``-auth`` argument).

The VM image has the desktop and ImageMagick ``import`` but not ``x11vnc``, ``websockify`` or
noVNC, and its outbound allowlist only reaches the model provider, so apt cannot fetch them there.
The API image carries an offline, digest-pinned bundle of them (``runtime/screen-tools``). When
the tools are missing, `ensure_desktop` uploads that bundle in chunks, the VM checks its SHA-256
and installs it with apt reading only the bundle, and the screen reports ``booting`` until then.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import logging
import os
import re
import shlex
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from demarly.features.managed_agents.boat import _STAGE_CHUNK, RELEASE_CHUNK_BYTES, BoatClient
from demarly.features.managed_agents.provider import ProviderError

from .provider import DesktopState, LiveTarget, Policy, Screenshot

VIEW_PORT = 6080
CONTROL_PORT = 6081
PORTS: dict[str, int] = {"view": VIEW_PORT, "control": CONTROL_PORT}
TARGET_TTL_SECONDS = 600.0
MAX_SCREENSHOT_BYTES = 4 * 1024 * 1024
MAX_SCREEN_TOOLS_BYTES = 64 * 1024 * 1024
SCREEN_TOOLS_PREFIX = "demarly-screen-tools-"
SCREEN_TOOLS_STAGE = "/opt/demarly-screen-tools/bootstrap"
INSTALL_TIMEOUT = 300
# Tools the bundle provides. ImageMagick `import` is part of the VM image.
INSTALLABLE = frozenset({"x11vnc", "websockify", "novnc"})

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

# Shared by every script: the display and, when the X server names one, its authority file.
_X_ENV = r"""
export DISPLAY=:0
xauth_file=$(ps -C Xorg,X,Xvfb -o args= 2>/dev/null | sed -n 's/.* -auth \([^ ]*\).*/\1/p' | head -n 1)
if [ -n "$xauth_file" ] && [ -r "$xauth_file" ]; then export XAUTHORITY="$xauth_file"; fi
listening() {
  if command -v ss >/dev/null 2>&1; then ss -4Hltn "sport = :$1" 2>/dev/null | grep -q .
  else python3 -c 'import socket,sys; socket.create_connection(("127.0.0.1",int(sys.argv[1])),1)' "$1" 2>/dev/null
  fi
}
""".strip()

ENSURE_DESKTOP = (
    _X_ENV
    + "\n"
    + r"""
for tool in x11vnc websockify; do
  command -v "$tool" >/dev/null 2>&1 || { echo "missing:$tool"; exit 3; }
done
[ -f /usr/share/novnc/core/rfb.js ] || { echo "missing:novnc"; exit 3; }
command -v import >/dev/null 2>&1 || { echo "missing:import"; exit 3; }
xdpyinfo >/dev/null 2>&1 || { echo "booting"; exit 0; }
logs=/var/log/demarly-screen
install -d -m 0700 "$logs"
# -rfbportv6: x11vnc otherwise also listens on [::1]:5900 whatever -rfbport says (even with -noipv6),
# so the view-only server would take the interactive server's port. websockify runs as nobody.
listening 5901 || x11vnc -display :0 -auth "${XAUTHORITY:-guess}" -rfbport 5901 -rfbportv6 5901 -localhost \
  -forever -shared -viewonly -nopw -bg -quiet -o "$logs/vnc-view.log" >/dev/null 2>&1
listening 5900 || x11vnc -display :0 -auth "${XAUTHORITY:-guess}" -rfbport 5900 -rfbportv6 5900 -localhost \
  -forever -shared -nopw -bg -quiet -o "$logs/vnc-control.log" >/dev/null 2>&1
listening 6080 || runuser -u nobody -- websockify -D --web /usr/share/novnc 6080 127.0.0.1:5901 >/dev/null 2>&1
listening 6081 || runuser -u nobody -- websockify -D --web /usr/share/novnc 6081 127.0.0.1:5900 >/dev/null 2>&1
tries=0
while [ "$tries" -lt 20 ]; do
  if listening 5901 && listening 5900 && listening 6080 && listening 6081; then echo running; exit 0; fi
  sleep 0.5
  tries=$((tries + 1))
done
echo failed
exit 1
""".strip()
)

DESKTOP_STATE = (
    _X_ENV
    + "\n"
    + r"""
if listening 6080 && listening 5901; then echo running
elif xdpyinfo >/dev/null 2>&1; then echo stopped
else echo booting; fi
""".strip()
)

SCREENSHOT = _X_ENV + "\n" + r"""import -silent -window root -resize '1280x800>' -quality 70 jpg:- | base64 -w0"""

# Runs after the chunks are staged. `{sha}` is the API's own validated digest, never VM or user text.
# A lock serialises concurrent installs; tools already present make it a no-op.
_INSTALL_TOOLS = (
    "set -eu; umask 022; s=" + SCREEN_TOOLS_STAGE + "/{sha}; "
    "exec 9>/run/demarly-screen-tools.lock; flock -w 240 9; "
    "if command -v x11vnc >/dev/null 2>&1 && command -v websockify >/dev/null 2>&1 "
    '&& [ -f /usr/share/novnc/core/rfb.js ]; then rm -rf -- "$s"; echo installed; exit 0; fi; '
    'd=$(mktemp -d); trap \'rm -rf -- "$d" "$s"\' EXIT; '
    'cat "$s"/[0-9][0-9][0-9][0-9] > "$d/b.tgz"; '
    'echo "{sha}  $d/b.tgz" | sha256sum -c - >/dev/null 2>&1 || {{ echo digest-mismatch; exit 65; }}; '
    'mkdir "$d/x"; tar -xzf "$d/b.tgz" -C "$d/x" --no-same-owner; '
    'sh "$d/x/install.sh"'
)


@dataclass(frozen=True)
class ScreenToolsBundle:
    """The offline screen tools archive built by ``runtime/screen-tools/build-bundle.sh``."""

    path: Path
    sha256: str

    def __post_init__(self) -> None:
        if not _SHA256_RE.match(self.sha256):
            raise ValueError("screen tools sha256 must be 64 lowercase hex characters")

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> ScreenToolsBundle | None:
        """``DEMARLY_BOAT_SCREEN_TOOLS_PATH`` + ``_SHA256``, or ``DEMARLY_BOAT_SCREEN_TOOLS_DIR`` holding
        one ``demarly-screen-tools-*.tar.gz`` with its ``.sha256``. None when neither is set."""
        env = dict(os.environ if env is None else env)
        if env.get("DEMARLY_BOAT_SCREEN_TOOLS_PATH"):
            return cls(
                path=Path(env["DEMARLY_BOAT_SCREEN_TOOLS_PATH"]),
                sha256=env.get("DEMARLY_BOAT_SCREEN_TOOLS_SHA256", "").lower(),
            )
        directory = env.get("DEMARLY_BOAT_SCREEN_TOOLS_DIR")
        if not directory:
            return None
        archives = list(Path(directory).glob(f"{SCREEN_TOOLS_PREFIX}*.tar.gz"))
        if len(archives) != 1:
            raise ValueError("A screen tools directory must contain one screen tools archive.")
        archive = archives[0]
        checksum = archive.with_name(archive.name.removesuffix(".tar.gz") + ".sha256").read_text("utf-8").split()
        return cls(path=archive, sha256=checksum[0].lower() if checksum else "")


logger = logging.getLogger(__name__)


def screen_tools_from_env() -> ScreenToolsBundle | None:
    """The configured bundle, or None (logged) when it is missing or misconfigured."""
    try:
        return ScreenToolsBundle.from_env()
    except (OSError, ValueError) as exc:
        logger.warning("agent_computer.screen_tools_unavailable: %s", exc)
        return None


# One install per sandbox at a time in this process. The VM-side lock covers other processes.
_INSTALLS: dict[str, asyncio.Task[None]] = {}


def _first_word(result: dict[str, Any]) -> str:
    stdout = result.get("stdout")
    lines = [line.strip() for line in stdout.splitlines() if line.strip()] if isinstance(stdout, str) else []
    return lines[-1] if lines else ""


def _missing(tool: str) -> ProviderError:
    return ProviderError("desktop_tools_missing", f"the VM lacks {tool} and Demarly cannot install it")


class BoatComputerProvider:
    name = "boat"

    def __init__(self, client: BoatClient, *, screen_tools: ScreenToolsBundle | None = None, clock=time.time) -> None:
        self.client = client
        self.screen_tools = screen_tools
        self.clock = clock
        self._targets: dict[tuple[str, str], LiveTarget] = {}
        self._target_lock = asyncio.Lock()

    async def _run(self, sandbox_id: str, script: str, *, stdin: str = "", timeout: int = 60) -> dict[str, Any]:
        return await self.client.run_command(
            sandbox_id, command=f"sh -c {shlex.quote(script)}", stdin=stdin, timeout=timeout, user="root"
        )

    async def ensure_desktop(self, sandbox_id: str) -> DesktopState:
        installed = False
        task = _INSTALLS.get(sandbox_id)
        if task is not None:
            if not task.done():
                return "booting"
            _INSTALLS.pop(sandbox_id, None)
            error = None if task.cancelled() else task.exception()
            if task.cancelled() or error is not None:
                if isinstance(error, ProviderError):
                    raise error
                raise ProviderError(
                    "desktop_tools_install_failed", "installing the screen tools failed", retryable=True
                )
            installed = True
        result = await self._run(sandbox_id, ENSURE_DESKTOP, timeout=90)
        word = _first_word(result)
        if word.startswith("missing:"):
            tool = word.removeprefix("missing:")
            if installed or tool not in INSTALLABLE or self.screen_tools is None:
                raise _missing(tool)
            _INSTALLS[sandbox_id] = asyncio.create_task(self._install_tools(sandbox_id, self.screen_tools))
            return "booting"
        if word == "booting":
            return "booting"
        if word != "running" or result.get("exitCode") not in (0, None):
            raise ProviderError("desktop_start_failed", "the screen transports did not start", retryable=True)
        # A new screen stack invalidates any cached upstream URL.
        async with self._target_lock:
            for key in [k for k in self._targets if k[0] == sandbox_id]:
                self._targets.pop(key, None)
        return "running"

    async def _install_tools(self, sandbox_id: str, bundle: ScreenToolsBundle) -> None:
        """Upload the bundle in replayable chunks, then verify and install it on the VM as root."""
        try:
            data = await asyncio.to_thread(bundle.path.read_bytes)
        except OSError as exc:
            raise ProviderError("invalid_screen_tools", "the screen tools bundle cannot be read") from exc
        if len(data) > MAX_SCREEN_TOOLS_BYTES:
            raise ProviderError("invalid_screen_tools", "the screen tools bundle is too large to upload")
        if hashlib.sha256(data).hexdigest() != bundle.sha256:
            raise ProviderError("invalid_screen_tools", "the screen tools bundle digest does not match")
        directory = f"{SCREEN_TOOLS_STAGE}/{bundle.sha256}"
        for offset in range(0, len(data), RELEASE_CHUNK_BYTES):
            script = _STAGE_CHUNK.format(directory=directory, index=f"{offset // RELEASE_CHUNK_BYTES:04d}")
            chunk = base64.b64encode(data[offset : offset + RELEASE_CHUNK_BYTES]).decode("ascii")
            result = await self._run(sandbox_id, script, stdin=chunk, timeout=60)
            if result.get("exitCode") != 0:
                raise ProviderError("screen_tools_upload_failed", retryable=True)
        result = await self._run(sandbox_id, _INSTALL_TOOLS.format(sha=bundle.sha256), timeout=INSTALL_TIMEOUT)
        word = _first_word(result)
        if result.get("exitCode") == 65 or word == "digest-mismatch":
            raise ProviderError(
                "screen_tools_digest_mismatch", "the uploaded screen tools did not verify", retryable=True
            )
        if result.get("exitCode") != 0 or word != "installed":
            raise ProviderError(
                "desktop_tools_install_failed", f"install exited {result.get('exitCode')}", retryable=True
            )

    async def desktop_state(self, sandbox_id: str) -> DesktopState:
        task = _INSTALLS.get(sandbox_id)
        if task is not None and not task.done():
            return "booting"
        word = _first_word(await self._run(sandbox_id, DESKTOP_STATE, timeout=30))
        return word if word in ("running", "booting", "stopped") else "stopped"  # type: ignore[return-value]

    async def screenshot(self, sandbox_id: str) -> Screenshot:
        result = await self._run(sandbox_id, SCREENSHOT, timeout=45)
        if result.get("stdoutTruncated"):
            raise ProviderError("screenshot_too_large", "the screenshot did not fit in one command reply")
        stdout = result.get("stdout")
        try:
            data = base64.b64decode(stdout.strip() if isinstance(stdout, str) else "", validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ProviderError("screenshot_failed", "the VM did not return an image") from exc
        if not data.startswith(b"\xff\xd8\xff") or len(data) > MAX_SCREENSHOT_BYTES:
            raise ProviderError("screenshot_failed", "the VM did not return a JPEG image")
        return Screenshot("image/jpeg", data)

    async def live_target(self, sandbox_id: str, policy: Policy) -> LiveTarget:
        key = (sandbox_id, policy)
        cached = self._targets.get(key)
        if cached is not None and (cached.expires_at or 0) > self.clock():
            return cached
        async with self._target_lock:
            now = self.clock()
            for expired in [k for k, target in self._targets.items() if (target.expires_at or 0) <= now]:
                del self._targets[expired]
            if key in self._targets:
                return self._targets[key]
            port = PORTS[policy]
            _, body = await self.client.request(
                "POST",
                f"/sandboxes/{sandbox_id}/host",
                what="host screen port",
                retry="safe",
                json_body={"port": port},
            )
            target = parse_host_response(body, port, expires_at=self.clock() + TARGET_TTL_SECONDS)
            self._targets[key] = target
            return target


@lru_cache(maxsize=1)
def computer_for_boat(client: BoatClient) -> BoatComputerProvider:
    """Keep port targets and their cookies across requests sharing the API's Boat client."""
    return BoatComputerProvider(client, screen_tools=screen_tools_from_env())


def parse_host_response(body: dict[str, Any], port: int, *, expires_at: float) -> LiveTarget:
    """Split Boat's token-gated URL into an origin and the query the proxy adds upstream."""
    url = body.get("url")
    if not isinstance(url, str) or body.get("port") not in (port, None):
        raise ProviderError("protocol_error", "host port -> response had no URL")
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise ProviderError("protocol_error", "host port -> URL is not HTTPS")
    query = {k: v for k, v in parse_qsl(parts.query, keep_blank_values=False) if k == "_token"}
    base = urlunsplit(("https", parts.netloc, parts.path.rstrip("/"), "", ""))
    return LiveTarget(kind="upstream", base_url=base, query=query, expires_at=expires_at)
