"""The computer (desktop) of a managed agent, behind one provider interface.

Structure follows Rakazo's computer runtime (https://github.com/elie222/rakazo, Apache-2.0,
`docs/computer-runtime.md`): the provider supplies desktop lifecycle, screenshots and a live
screen target; Demarly keeps the control lease, the revocable view/control capabilities and the
screen proxy, so provider credentials and raw provider URLs never reach the browser. No code was
copied; the design was reimplemented for Demarly.

`get_computer_provider()` follows the managed-agent provider (`DEMARLY_MANAGED_AGENTS_PROVIDER`):

* ``fake`` -> `FakeComputerProvider`: a credential-free local desktop whose state lives in SQLite
  under ``DATA_DIR/agent_computer/``. Its live screen is served in-process by the proxy.
* ``boat`` -> `BoatComputerProvider` (see `boat_desktop.py`), using the API's Boat client.

`DEMARLY_COMPUTER_PROVIDER=off` turns the feature off without touching managed agents.
"""

from __future__ import annotations

import asyncio
import html
import os
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.cookiejar import Cookie
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable
from uuid import UUID

from demarly.features.managed_agents.provider import ProviderError, configured_provider_name, get_provider

COMPUTER_ENV = "DEMARLY_COMPUTER_PROVIDER"
DesktopState = Literal["running", "booting", "stopped"]
Policy = Literal["view", "control"]

SCREEN_WIDTH = 1280
SCREEN_HEIGHT = 800
MAX_NOTE_CHARS = 2000


@dataclass(frozen=True)
class Screenshot:
    content_type: str
    data: bytes


@dataclass
class PortAuth:
    """The HTTP port cookie, shared by concurrent module requests for one target."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    cookie: Cookie | None = field(default=None, repr=False)


@dataclass(frozen=True)
class LiveTarget:
    """Where the proxy finds a live screen. Server-side only; never serialised to the browser.

    ``local``: the provider serves the screen in-process (the fake).
    ``upstream``: an HTTP(S) noVNC origin the proxy forwards to, with query parameters (such as a
    provider access token) used for the upstream handshake.
    """

    kind: Literal["local", "upstream"]
    base_url: str = ""
    query: dict[str, str] = field(default_factory=dict, repr=False)
    expires_at: float | None = None
    port_auth: PortAuth = field(default_factory=PortAuth, init=False, repr=False, compare=False)


@runtime_checkable
class ComputerProvider(Protocol):
    name: str

    async def ensure_desktop(self, sandbox_id: str) -> DesktopState:
        """Start (or confirm) the screen stack on a running VM. Idempotent."""
        ...

    async def desktop_state(self, sandbox_id: str) -> DesktopState: ...

    async def screenshot(self, sandbox_id: str) -> Screenshot: ...

    async def live_target(self, sandbox_id: str, policy: Policy) -> LiveTarget:
        """The screen for a view-only or an interactive session. View targets never accept input."""
        ...


# --------------------------------------------------------------------------------------------
# Local fake
# --------------------------------------------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS desktops (
    sandbox_id TEXT PRIMARY KEY,
    running INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '',
    clicks INTEGER NOT NULL DEFAULT 0,
    last_x INTEGER,
    last_y INTEGER,
    revision INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL
);
"""


class FakeComputerProvider:
    """A small simulated desktop: one notes window that a person in control can type into and
    click on. Screenshots are SVG renders of the same state, so a takeover shows in the thumbnail."""

    name = "fake"

    def __init__(self, path: Path, *, clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path)
        self.clock = clock

    def _tx(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.executescript(_SCHEMA)
            conn.execute("BEGIN IMMEDIATE")
            try:
                result = fn(conn)
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
            return result
        finally:
            conn.close()

    async def _run(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        return await asyncio.to_thread(self._tx, fn)

    def _row(self, conn: sqlite3.Connection, sandbox_id: str) -> sqlite3.Row | None:
        return conn.execute("SELECT * FROM desktops WHERE sandbox_id = ?", (sandbox_id,)).fetchone()

    async def ensure_desktop(self, sandbox_id: str) -> DesktopState:
        def op(conn: sqlite3.Connection) -> DesktopState:
            if self._row(conn, sandbox_id) is None:
                conn.execute(
                    "INSERT INTO desktops (sandbox_id, running, updated_at) VALUES (?, 1, ?)",
                    (sandbox_id, self.clock()),
                )
            else:
                conn.execute(
                    "UPDATE desktops SET running = 1, updated_at = ? WHERE sandbox_id = ?", (self.clock(), sandbox_id)
                )
            return "running"

        return await self._run(op)

    async def desktop_state(self, sandbox_id: str) -> DesktopState:
        def op(conn: sqlite3.Connection) -> DesktopState:
            row = self._row(conn, sandbox_id)
            return "running" if row is not None and row["running"] else "stopped"

        return await self._run(op)

    async def state(self, sandbox_id: str) -> dict[str, Any]:
        def op(conn: sqlite3.Connection) -> dict[str, Any]:
            row = self._row(conn, sandbox_id)
            if row is None or not row["running"]:
                raise ProviderError("desktop_not_running", "the desktop is not running")
            return {
                "note": row["note"],
                "clicks": row["clicks"],
                "last": [row["last_x"], row["last_y"]] if row["last_x"] is not None else None,
                "revision": row["revision"],
            }

        return await self._run(op)

    async def apply_input(self, sandbox_id: str, event: dict[str, Any]) -> dict[str, Any]:
        """One input event from a person in control, like a VNC client sends:
        ``{"type": "key", "key": "a" | "Enter" | "Backspace"}`` types into the notes window and
        ``{"type": "click", "x": int, "y": int}`` clicks at a screen pixel."""
        kind = event.get("type")
        key = event.get("key")
        x, y = event.get("x"), event.get("y")
        if kind == "key":
            if not isinstance(key, str) or not (key in ("Enter", "Backspace") or (len(key) == 1 and key.isprintable())):
                raise ProviderError("invalid_input", "key must be one printable character, Enter or Backspace")
        elif kind == "click":
            if not all(isinstance(v, int) and not isinstance(v, bool) for v in (x, y)):
                raise ProviderError("invalid_input", "x and y must be integers")
        else:
            raise ProviderError("invalid_input", "unknown input type")

        def op(conn: sqlite3.Connection) -> None:
            row = self._row(conn, sandbox_id)
            if row is None or not row["running"]:
                raise ProviderError("desktop_not_running", "the desktop is not running")
            if kind == "key":
                note = row["note"]
                typed = "\n" if key == "Enter" else key
                note = note[:-1] if key == "Backspace" else note + typed
                conn.execute(
                    "UPDATE desktops SET note = ?, revision = revision + 1, updated_at = ? WHERE sandbox_id = ?",
                    (note[-MAX_NOTE_CHARS:], self.clock(), sandbox_id),
                )
            else:
                conn.execute(
                    "UPDATE desktops SET last_x = ?, last_y = ?, clicks = clicks + 1, revision = revision + 1,"
                    " updated_at = ? WHERE sandbox_id = ?",
                    (max(0, min(SCREEN_WIDTH, x)), max(0, min(SCREEN_HEIGHT, y)), self.clock(), sandbox_id),
                )

        await self._run(op)
        return await self.state(sandbox_id)

    async def screenshot(self, sandbox_id: str) -> Screenshot:
        state = await self.state(sandbox_id)
        return Screenshot("image/svg+xml", render_fake_screen(state, clock=self.clock()).encode("utf-8"))

    async def live_target(self, sandbox_id: str, policy: Policy) -> LiveTarget:
        if await self.desktop_state(sandbox_id) != "running":
            raise ProviderError("desktop_not_running", "the desktop is not running")
        return LiveTarget(kind="local")


def render_fake_screen(state: dict[str, Any], *, clock: float) -> str:
    """An SVG frame of the fake desktop. Text is escaped; the SVG has no scripts or links."""
    lines = (state.get("note") or "").splitlines()[:14] or ["(empty note)"]
    note = "".join(
        f'<tspan x="96" dy="{0 if i == 0 else 30}">{html.escape(line[:70])}</tspan>' for i, line in enumerate(lines)
    )
    stamp = time.strftime("%H:%M:%S", time.gmtime(clock))
    last = state.get("last")
    marker = (
        f'<circle cx="{int(last[0])}" cy="{int(last[1])}" r="10" fill="none" stroke="#1a1a17" stroke-width="3"/>'
        if last
        else ""
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{SCREEN_WIDTH}" height="{SCREEN_HEIGHT}" '
        f'viewBox="0 0 {SCREEN_WIDTH} {SCREEN_HEIGHT}">'
        '<rect width="100%" height="100%" fill="#2f3a2c"/>'
        f'<rect x="0" y="{SCREEN_HEIGHT - 40}" width="{SCREEN_WIDTH}" height="40" fill="#1a1a17"/>'
        f'<text x="{SCREEN_WIDTH - 24}" y="{SCREEN_HEIGHT - 14}" fill="#f2efe4" font-family="monospace" '
        f'font-size="18" text-anchor="end">{stamp} UTC</text>'
        f'<text x="24" y="{SCREEN_HEIGHT - 14}" fill="#f2efe4" font-family="monospace" font-size="18">'
        "Demo computer (simulated)</text>"
        '<rect x="64" y="64" width="760" height="520" fill="#f2efe4" stroke="#1a1a17" stroke-width="2"/>'
        '<rect x="64" y="64" width="760" height="40" fill="#d9f26b" stroke="#1a1a17" stroke-width="2"/>'
        '<text x="84" y="92" fill="#1a1a17" font-family="sans-serif" font-size="20">notes.txt</text>'
        f'<text x="96" y="148" fill="#1a1a17" font-family="monospace" font-size="20">{note}</text>'
        f'<text x="860" y="96" fill="#f2efe4" font-family="sans-serif" font-size="18">'
        f"Clicks: {int(state.get('clicks') or 0)}</text>"
        f"{marker}</svg>"
    )


# --------------------------------------------------------------------------------------------
# Selection
# --------------------------------------------------------------------------------------------


def fake_computer_path(data_dir: Path | None = None) -> Path:
    if data_dir is None:
        from demarly.config import get_settings

        data_dir = get_settings().data_dir
    return Path(data_dir) / "agent_computer" / "fake_computer.sqlite3"


def computer_enabled() -> bool:
    return os.environ.get(COMPUTER_ENV, "").strip().lower() not in ("off", "0", "false", "none")


def get_computer_provider(bound: str, tenant_id: UUID) -> ComputerProvider | None:
    """The computer provider for an agent bound to managed provider `bound`, or None when the
    feature is off or this process runs another managed provider."""
    if not computer_enabled() or configured_provider_name() != bound:
        return None
    if bound == "fake":
        return FakeComputerProvider(fake_computer_path())
    if bound == "boat":
        from demarly.features.managed_agents.boat import BoatProvider

        from .boat_desktop import computer_for_boat

        managed = get_provider(tenant_id)
        if isinstance(managed, BoatProvider):
            return computer_for_boat(managed.client)
    return None


__all__ = [
    "ComputerProvider",
    "DesktopState",
    "FakeComputerProvider",
    "LiveTarget",
    "Policy",
    "ProviderError",
    "Screenshot",
    "get_computer_provider",
]
