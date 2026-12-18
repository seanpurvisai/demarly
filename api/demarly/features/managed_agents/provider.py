"""Managed-agent compute provider contract and the durable local fake.

The control plane talks to one `ManagedProvider`. `get_provider()` picks it from the process
environment (`DEMARLY_MANAGED_AGENTS_PROVIDER`):

* ``fake`` -> `FakeProvider`, a local, credential-free stand-in for Boat plus the in-VM runtime.
* ``boat`` -> the explicitly configured live provider, initialized by the API lifespan.
* unset or invalid configuration -> ``None``: managed agents are unavailable.

The fake keeps its state in SQLite under ``<data_dir>/managed_agents/fake_provider.sqlite3`` so
several API processes (or a restarted one) see the same sandboxes and runs. Runs progress on the
wall clock, not on reads, so a run started before the API stops is finished when it comes back,
which is how the real VM-local runtime behaves.

Command operations (the same versioned envelope the VM's ``agentctl`` shim accepts):

=================  ==========================================  ===================================
operation          payload                                     result
=================  ==========================================  ===================================
``health``         ``{}``                                      ``{"ready": true, ...}``
``start_run``      ``{run_id, session_id, model_id, input}``   ``{"run_id", "session_id"}``
``read_run_events````{run_id, after_seq}``                     ``{"found", "events", "state"}``
``cancel_run``     ``{run_id}``                                ``{"confirmed": bool}``
``drain``          ``{}``                                      ``{"draining": true, "active_runs"}``
=================  ==========================================  ===================================
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import sqlite3
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable
from uuid import UUID

PROVIDER_ENV = "DEMARLY_MANAGED_AGENTS_PROVIDER"
FAKE_STEP_ENV = "DEMARLY_FAKE_PROVIDER_STEP_SECONDS"
FAKE_PROVISION_POLLS_ENV = "DEMARLY_FAKE_PROVIDER_PROVISION_POLLS"

SandboxStatus = Literal["ready", "provisioning", "stopped", "missing", "deleting"]
RunState = Literal["unknown", "running", "done", "cancelled", "failed"]
EventKind = Literal["assistant", "result", "cancelled", "failed"]

SANDBOX_STATUSES: frozenset[str] = frozenset({"ready", "provisioning", "stopped", "missing", "deleting"})
COMMAND_OPERATIONS: frozenset[str] = frozenset({"health", "start_run", "read_run_events", "cancel_run", "drain"})
RUNTIME_PROTOCOL = 1
FAKE_RUNTIME_VERSION = "fake-0.1.0"
DEFAULT_BOAT_NETWORK = {"inbound": "boat-only", "mode": "allow", "allow": ["openrouter.ai"]}
_INFERENCE_KEY = re.compile(r"^[A-Za-z0-9_-]{12,512}$")
_MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/+-]{0,199}$")

if TYPE_CHECKING:
    from .boat import BoatClient

_boat_client: BoatClient | None = None
_boat_model_key: str | None = None

MAX_KEY_LENGTH = 200
MAX_INPUT_BYTES = 64 * 1024
MAX_EVENTS_PER_PAGE = 100
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,199}$")
_SECRETISH_RE = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._\-]+|(?:sk|pk|api|key|token)[-_][A-Za-z0-9_\-]{8,}|[A-Za-z0-9+/]{40,}={0,2})"
)


# --------------------------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------------------------


def sanitize_detail(text: object, *, limit: int = 300) -> str:
    """One line, bounded, with anything that looks like a credential replaced."""
    flat = " ".join(str(text).split())
    flat = _SECRETISH_RE.sub("[redacted]", flat)
    return flat[:limit]


class ProviderError(Exception):
    """A provider call that did not succeed.

    `code` is a stable machine word the control plane can branch on (and store as the sanitized
    error code). `retryable` is True when the same call may be repeated; for a call with side
    effects that is only set when the provider refused it or the effect is safely idempotent.
    `ambiguous` is True when the effect may or may not have been applied (read state before acting).
    `detail` never contains credentials or raw provider bodies.
    """

    def __init__(
        self,
        code: str,
        detail: str = "",
        *,
        retryable: bool = False,
        ambiguous: bool = False,
        retry_after: float | None = None,
        status: int | None = None,
    ) -> None:
        self.code = code
        self.detail = sanitize_detail(detail)
        self.retryable = retryable
        self.ambiguous = ambiguous
        self.retry_after = retry_after
        self.status = status
        super().__init__(f"{code}: {self.detail}" if self.detail else code)


# --------------------------------------------------------------------------------------------
# Contract
# --------------------------------------------------------------------------------------------


@runtime_checkable
class ManagedProvider(Protocol):
    """Compute for one managed agent: a dedicated VM with the Demarly runtime installed."""

    name: str

    async def create(self, *, request_key: str, agent_id: UUID) -> str:
        """Allocate the agent's VM. The same `request_key` always returns the same sandbox ID."""
        ...

    async def status(self, sandbox_id: str) -> str:
        """One of ready, provisioning, stopped, missing, deleting."""
        ...

    async def prepare(self, sandbox_id: str) -> None:
        """Install or verify the runtime on a ready VM. Idempotent."""
        ...

    async def start(self, sandbox_id: str) -> None: ...

    async def stop(self, sandbox_id: str) -> None: ...

    async def delete(self, sandbox_id: str) -> None:
        """Request permanent deletion. Idempotent; poll `status` until it reports missing."""
        ...

    async def command(self, sandbox_id: str, operation: str, payload: dict) -> dict:
        """Run one runtime command (see module docstring) and return its structured result."""
        ...


# --------------------------------------------------------------------------------------------
# Command validation shared by the fake and the Boat transport
# --------------------------------------------------------------------------------------------


def _require_id(payload: dict, field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not _ID_RE.match(value):
        raise ProviderError("invalid_payload", f"{field} must be a short identifier string")
    return value


def validate_command(operation: str, payload: Any) -> dict:
    """Check an operation and payload before it leaves the process. Returns a clean copy."""
    if operation not in COMMAND_OPERATIONS:
        raise ProviderError("unsupported_operation", f"unknown operation {operation!r}")
    if not isinstance(payload, dict):
        raise ProviderError("invalid_payload", "payload must be an object")
    if operation in ("health", "drain"):
        return {}
    if operation == "start_run":
        text = payload.get("input")
        if not isinstance(text, str):
            raise ProviderError("invalid_payload", "input must be a string")
        if len(text.encode("utf-8")) > MAX_INPUT_BYTES:
            raise ProviderError("invalid_payload", "input is too large")
        model = payload.get("model_id")
        if not isinstance(model, str) or not _MODEL_ID.fullmatch(model):
            raise ProviderError("invalid_payload", "model_id must be a non-empty string")
        return {
            "run_id": _require_id(payload, "run_id"),
            "session_id": _require_id(payload, "session_id"),
            "model_id": model,
            "input": text,
        }
    if operation == "read_run_events":
        after = payload.get("after_seq", 0)
        if isinstance(after, bool) or not isinstance(after, int) or after < 0:
            raise ProviderError("invalid_payload", "after_seq must be a non-negative integer")
        return {"run_id": _require_id(payload, "run_id"), "after_seq": after}
    # cancel_run
    return {"run_id": _require_id(payload, "run_id")}


def input_digest(session_id: str, model_id: str, text: str) -> str:
    return hashlib.sha256(json.dumps([session_id, model_id, text]).encode("utf-8")).hexdigest()


def simulated_reply(model_id: str, text: str) -> list[str]:
    """Deterministic, visibly simulated output that depends on the model and the input."""
    digest = hashlib.sha256(f"{model_id}\n{text}".encode()).hexdigest()[:8]
    words = len(text.split())
    preview = " ".join(text.split())[:160]
    return [
        f"[simulated {model_id}] No model was called; this is the local fake runtime. ",
        f'I received {words} word{"s" if words != 1 else ""}: "{preview}". ',
        f"Reply fingerprint {digest}.",
    ]


# --------------------------------------------------------------------------------------------
# Durable fake
# --------------------------------------------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sandboxes (
    sandbox_id TEXT PRIMARY KEY,
    request_key TEXT NOT NULL UNIQUE,
    agent_id TEXT NOT NULL,
    state TEXT NOT NULL,
    polls_left INTEGER NOT NULL,
    prepared INTEGER NOT NULL DEFAULT 0,
    draining INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    sandbox_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    session_id TEXT,
    model_id TEXT,
    digest TEXT,
    cancelled_at REAL,
    created_at REAL NOT NULL,
    PRIMARY KEY (sandbox_id, run_id)
);
CREATE TABLE IF NOT EXISTS events (
    sandbox_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    kind TEXT NOT NULL,
    text TEXT,
    due_at REAL NOT NULL,
    PRIMARY KEY (sandbox_id, run_id, seq)
);
"""

_TERMINAL_KINDS = {"result": "done", "cancelled": "cancelled", "failed": "failed"}


class FakeProvider:
    """A durable, deterministic stand-in for one Boat account plus the in-VM runtime.

    * `create` allocates a sandbox in ``provisioning``; it reports ``ready`` after
      `provision_polls` calls to `status` (default 1), like a VM that boots while you poll.
    * `command` needs a ready, prepared sandbox. Runs emit assistant chunks and a result spaced
      `step_seconds` apart on the wall clock (default 0.2 s).
    * Inputs containing ``[fake:fail]`` end in a ``failed`` event, for error-path tests.
    """

    name = "fake"

    def __init__(
        self,
        path: Path,
        *,
        step_seconds: float | None = None,
        provision_polls: int | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.path = Path(path)
        self.step_seconds = (
            step_seconds if step_seconds is not None else _env_float(FAKE_STEP_ENV, 0.2, low=0.0, high=60.0)
        )
        self.provision_polls = (
            provision_polls if provision_polls is not None else int(_env_float(FAKE_PROVISION_POLLS_ENV, 1, 0, 50))
        )
        self.clock = clock
        self._ready = False

    # -- storage -------------------------------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        if not self._ready:
            conn.executescript(_SCHEMA)
            self._ready = True
        return conn

    def _tx(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        conn = self._connect()
        try:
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

    @staticmethod
    def _sandbox(conn: sqlite3.Connection, sandbox_id: str) -> sqlite3.Row | None:
        return conn.execute("SELECT * FROM sandboxes WHERE sandbox_id = ?", (sandbox_id,)).fetchone()

    def _touch(self, conn: sqlite3.Connection, sandbox_id: str, **fields: Any) -> None:
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(
            f"UPDATE sandboxes SET {sets}, updated_at = ? WHERE sandbox_id = ?",
            (*fields.values(), self.clock(), sandbox_id),
        )

    # -- lifecycle -----------------------------------------------------------------------------

    async def create(self, *, request_key: str, agent_id: UUID) -> str:
        if not isinstance(request_key, str) or not request_key or len(request_key) > MAX_KEY_LENGTH:
            raise ProviderError("invalid_request", "request_key must be a non-empty string")
        agent = str(UUID(str(agent_id)))

        def op(conn: sqlite3.Connection) -> str:
            row = conn.execute("SELECT * FROM sandboxes WHERE request_key = ?", (request_key,)).fetchone()
            if row is not None:
                if row["agent_id"] != agent:
                    raise ProviderError("idempotency_conflict", "request key reused for another agent")
                return row["sandbox_id"]
            sandbox_id = f"fake-{uuid.uuid4().hex[:20]}"
            now = self.clock()
            state = "provisioning" if self.provision_polls > 0 else "ready"
            conn.execute(
                "INSERT INTO sandboxes (sandbox_id, request_key, agent_id, state, polls_left, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (sandbox_id, request_key, agent, state, self.provision_polls, now, now),
            )
            return sandbox_id

        return await self._run(op)

    async def status(self, sandbox_id: str) -> str:
        def op(conn: sqlite3.Connection) -> str:
            row = self._sandbox(conn, sandbox_id)
            if row is None or row["state"] == "missing":
                return "missing"
            state = row["state"]
            if state in ("provisioning", "deleting"):
                left = row["polls_left"] - 1
                if left <= 0:
                    nxt = "ready" if state == "provisioning" else "missing"
                    self._touch(conn, sandbox_id, state=nxt, polls_left=0)
                    if nxt == "missing":
                        conn.execute("DELETE FROM events WHERE sandbox_id = ?", (sandbox_id,))
                        conn.execute("DELETE FROM runs WHERE sandbox_id = ?", (sandbox_id,))
                else:
                    self._touch(conn, sandbox_id, polls_left=left)
            return state

        return await self._run(op)

    def _live(self, conn: sqlite3.Connection, sandbox_id: str) -> sqlite3.Row:
        row = self._sandbox(conn, sandbox_id)
        if row is None or row["state"] in ("missing", "deleting"):
            raise ProviderError("sandbox_missing", "sandbox does not exist", status=404)
        return row

    async def prepare(self, sandbox_id: str) -> None:
        def op(conn: sqlite3.Connection) -> None:
            row = self._live(conn, sandbox_id)
            if row["state"] != "ready":
                raise ProviderError("sandbox_not_ready", f"sandbox is {row['state']}", retryable=True)
            if not row["prepared"]:
                self._touch(conn, sandbox_id, prepared=1)

        await self._run(op)

    async def start(self, sandbox_id: str) -> None:
        def op(conn: sqlite3.Connection) -> None:
            row = self._live(conn, sandbox_id)
            if row["state"] == "stopped":
                self._touch(conn, sandbox_id, state="ready", draining=0)

        await self._run(op)

    async def stop(self, sandbox_id: str) -> None:
        def op(conn: sqlite3.Connection) -> None:
            row = self._live(conn, sandbox_id)
            if row["state"] == "provisioning":
                raise ProviderError("sandbox_not_ready", "sandbox is still provisioning", retryable=True)
            if row["state"] == "ready":
                self._touch(conn, sandbox_id, state="stopped")

        await self._run(op)

    async def delete(self, sandbox_id: str) -> None:
        def op(conn: sqlite3.Connection) -> None:
            row = self._sandbox(conn, sandbox_id)
            if row is None or row["state"] in ("missing", "deleting"):
                return
            self._touch(conn, sandbox_id, state="deleting", polls_left=1)

        await self._run(op)

    # -- runtime commands ----------------------------------------------------------------------

    async def command(self, sandbox_id: str, operation: str, payload: dict) -> dict:
        clean = validate_command(operation, payload)

        def op(conn: sqlite3.Connection) -> dict:
            row = self._live(conn, sandbox_id)
            if row["state"] == "stopped":
                raise ProviderError("sandbox_stopped", "sandbox is stopped")
            if row["state"] != "ready":
                raise ProviderError("sandbox_not_ready", f"sandbox is {row['state']}", retryable=True)
            if not row["prepared"]:
                raise ProviderError("runtime_not_installed", "runtime is not prepared", retryable=True)
            return getattr(self, f"_op_{operation}")(conn, row, clean)

        return await self._run(op)

    def _op_health(self, conn: sqlite3.Connection, row: sqlite3.Row, _: dict) -> dict:
        return {
            "ready": not row["draining"],
            "protocol": RUNTIME_PROTOCOL,
            "runtime_version": FAKE_RUNTIME_VERSION,
            "engine": "simulated",
            "agent_id": row["agent_id"],
        }

    def _op_drain(self, conn: sqlite3.Connection, row: sqlite3.Row, _: dict) -> dict:
        self._touch(conn, row["sandbox_id"], draining=1)
        now = self.clock()
        runs = conn.execute("SELECT run_id FROM runs WHERE sandbox_id = ?", (row["sandbox_id"],)).fetchall()
        active = sum(1 for r in runs if self._state(conn, row["sandbox_id"], r["run_id"], now) == "running")
        return {"draining": True, "active_runs": active}

    def _op_start_run(self, conn: sqlite3.Connection, row: sqlite3.Row, p: dict) -> dict:
        sid = row["sandbox_id"]
        digest = input_digest(p["session_id"], p["model_id"], p["input"])
        existing = conn.execute("SELECT * FROM runs WHERE sandbox_id = ? AND run_id = ?", (sid, p["run_id"])).fetchone()
        if existing is not None:
            if existing["digest"] is None:  # cancelled before it started: claim the tombstone's slot
                conn.execute(
                    "UPDATE runs SET session_id = ?, model_id = ?, digest = ? WHERE sandbox_id = ? AND run_id = ?",
                    (p["session_id"], p["model_id"], digest, sid, p["run_id"]),
                )
            elif existing["digest"] != digest:
                raise ProviderError("run_conflict", "run ID reused with different input")
            return {"run_id": p["run_id"], "session_id": p["session_id"]}
        if row["draining"]:
            raise ProviderError("runtime_draining", "runtime is draining and accepts no new runs")
        now = self.clock()
        conn.execute(
            "INSERT INTO runs (sandbox_id, run_id, session_id, model_id, digest, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (sid, p["run_id"], p["session_id"], p["model_id"], digest, now),
        )
        chunks = simulated_reply(p["model_id"], p["input"])
        script: list[tuple[str, str]] = [("assistant", c) for c in chunks]
        if "[fake:fail]" in p["input"]:
            script = [*script[:1], ("failed", "simulated failure requested by input")]
        else:
            script.append(("result", "".join(chunks)))
        for i, (kind, text) in enumerate(script, start=1):
            conn.execute(
                "INSERT INTO events (sandbox_id, run_id, seq, kind, text, due_at) VALUES (?, ?, ?, ?, ?, ?)",
                (sid, p["run_id"], i, kind, text, now + i * self.step_seconds),
            )
        return {"run_id": p["run_id"], "session_id": p["session_id"]}

    @staticmethod
    def _state(conn: sqlite3.Connection, sid: str, run_id: str, now: float) -> str:
        rows = conn.execute(
            "SELECT kind FROM events WHERE sandbox_id = ? AND run_id = ? AND due_at <= ? ORDER BY seq",
            (sid, run_id, now),
        ).fetchall()
        for r in rows:
            if r["kind"] in _TERMINAL_KINDS:
                return _TERMINAL_KINDS[r["kind"]]
        run = conn.execute("SELECT digest FROM runs WHERE sandbox_id = ? AND run_id = ?", (sid, run_id)).fetchone()
        if run is None:
            return "unknown"
        return "running"

    def _op_read_run_events(self, conn: sqlite3.Connection, row: sqlite3.Row, p: dict) -> dict:
        sid = row["sandbox_id"]
        run = conn.execute("SELECT * FROM runs WHERE sandbox_id = ? AND run_id = ?", (sid, p["run_id"])).fetchone()
        if run is None:
            return {"found": False, "events": [], "state": "unknown"}
        now = self.clock()
        rows = conn.execute(
            "SELECT seq, kind, text FROM events WHERE sandbox_id = ? AND run_id = ? AND seq > ? AND due_at <= ?"
            " ORDER BY seq LIMIT ?",
            (sid, p["run_id"], p["after_seq"], now, MAX_EVENTS_PER_PAGE),
        ).fetchall()
        events = []
        for r in rows:
            event: dict[str, Any] = {"seq": r["seq"], "kind": r["kind"]}
            if r["text"] is not None:
                event["text"] = r["text"]
            events.append(event)
        return {"found": True, "events": events, "state": self._state(conn, sid, p["run_id"], now)}

    def _op_cancel_run(self, conn: sqlite3.Connection, row: sqlite3.Row, p: dict) -> dict:
        sid = row["sandbox_id"]
        now = self.clock()
        run = conn.execute("SELECT * FROM runs WHERE sandbox_id = ? AND run_id = ?", (sid, p["run_id"])).fetchone()
        if run is None:
            # Cancel before start (a lost start acknowledgement): leave a tombstone so a late
            # start_run for this ID can never begin work.
            conn.execute(
                "INSERT INTO runs (sandbox_id, run_id, cancelled_at, created_at) VALUES (?, ?, ?, ?)",
                (sid, p["run_id"], now, now),
            )
            conn.execute(
                "INSERT INTO events (sandbox_id, run_id, seq, kind, text, due_at) VALUES (?, ?, 1, 'cancelled', ?, ?)",
                (sid, p["run_id"], "cancelled before start", now),
            )
            return {"confirmed": True}
        state = self._state(conn, sid, p["run_id"], now)
        if state == "cancelled":
            return {"confirmed": True}
        if state != "running":
            return {"confirmed": False}
        conn.execute("DELETE FROM events WHERE sandbox_id = ? AND run_id = ? AND due_at > ?", (sid, p["run_id"], now))
        last = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS seq FROM events WHERE sandbox_id = ? AND run_id = ?", (sid, p["run_id"])
        ).fetchone()["seq"]
        conn.execute(
            "INSERT INTO events (sandbox_id, run_id, seq, kind, text, due_at) VALUES (?, ?, ?, 'cancelled', ?, ?)",
            (sid, p["run_id"], last + 1, "cancelled on request", now),
        )
        conn.execute("UPDATE runs SET cancelled_at = ? WHERE sandbox_id = ? AND run_id = ?", (now, sid, p["run_id"]))
        return {"confirmed": True}


def _env_float(name: str, default: float, low: float, high: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return min(max(value, low), high)


def fake_state_path(data_dir: Path | None = None) -> Path:
    if data_dir is None:
        from demarly.config import get_settings

        data_dir = get_settings().data_dir
    return Path(data_dir) / "managed_agents" / "fake_provider.sqlite3"


def configured_provider_name() -> Literal["fake", "boat"] | None:
    choice = os.environ.get(PROVIDER_ENV, "").strip().lower()
    if choice == "fake":
        return "fake"
    if choice == "boat" and _boat_client is not None:
        return "boat"
    return None


def configured_boat_size() -> str:
    return _boat_client.config.size if _boat_client else "small"


def openrouter_key() -> str:
    from demarly.config import get_settings

    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        settings = get_settings()
        if (settings.router_model_base_url or "").rstrip("/") == "https://openrouter.ai/api/v1":
            key = (settings.router_model_api_key or "").strip()
    if not _INFERENCE_KEY.fullmatch(key):
        raise ValueError("Configure an OpenRouter inference API key.")
    return key


@asynccontextmanager
async def configure_boat_provider() -> AsyncIterator[None]:
    """Share one authenticated transport and rate limiter per API process."""
    global _boat_client, _boat_model_key
    if os.environ.get(PROVIDER_ENV, "").strip().lower() != "boat":
        yield
        return
    from dataclasses import replace

    from .boat import DEFAULT_BASE_URL, BoatClient, BoatConfig

    try:
        config = BoatConfig.from_env()
        network = config.network if config.network is not None else DEFAULT_BOAT_NETWORK
        if (
            config.base_url.rstrip("/") != DEFAULT_BASE_URL
            or config.size not in ("small", "default")
            or config.release is None
            or network.get("mode") != "allow"
            or network.get("inbound") != "boat-only"
            or "openrouter.ai" not in network.get("allow", [])
        ):
            raise ValueError("Configure the live Boat host, release, size and private inference network.")
        _boat_model_key = openrouter_key()
        _boat_client = BoatClient(replace(config, network=network))
    except (ValueError, OSError, TypeError, AttributeError):
        logging.getLogger(__name__).error("Managed Boat agents unavailable: invalid live configuration.")
    try:
        yield
    finally:
        client = _boat_client
        _boat_client = None
        _boat_model_key = None
        if client is not None:
            await client.aclose()


def get_provider(tenant_id: UUID | None = None) -> ManagedProvider | None:
    name = configured_provider_name()
    if name == "fake":
        return FakeProvider(fake_state_path())
    if name == "boat" and _boat_client is not None and _boat_model_key and tenant_id is not None:
        from .boat import BoatProvider
        from .boat_storage import BoatDeletionStorage

        return BoatProvider(
            _boat_client,
            ledger=BoatDeletionStorage(tenant_id),
            model_api_key=_boat_model_key,
        )
    return None
