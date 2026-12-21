"""Boat REST transport for managed agents (https://docs.boat.dev/api/v1).

The API enables this client only with the explicit live mode and complete pilot configuration.
See `tests/managed_agents/test_provider_boat_live.py` for the separate live contract test.

Design (ported in spirit from Rakazo's boat-client/boat-errors, Apache-2.0; no code copied):

* One `BoatClient` per account credential, with a shared back-off gate so a 429 or 503 slows every
  caller on that client, bounded jittered retries, and an explicit retry class per call:
  ``safe`` (reads, create with an Idempotency-Key, stop which Boat deduplicates) retries on any
  retryable error including ambiguous ones; ``refused`` retries only when Boat refused the call
  before doing anything (429, 503, 409 in-progress/starting); ``none`` never retries.
* Every failure becomes a `ProviderError` with a stable code, ``retryable`` and ``ambiguous`` flags,
  and a detail line that carries the HTTP status, Boat's error code and request ID but never the
  response body, headers or credentials.
* The VM is created with ``noEnv: true`` and ``ttlSeconds: null`` (no inherited account secrets,
  no auto-stop) and a deterministic body, so a lost acknowledgement can be retried with the same
  Idempotency-Key for 24 hours.
* Runtime commands run one fixed program (`agentctl`) with the JSON request on stdin, which Boat
  keeps out of command history. VM output is untrusted and validated before it is returned.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import random
import re
import shlex
import sqlite3
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol
from uuid import UUID

import httpx

from demarly.features.managed_agents.provider import (
    MAX_EVENTS_PER_PAGE,
    MAX_INPUT_BYTES,
    MAX_KEY_LENGTH,
    RUNTIME_PROTOCOL,
    ProviderError,
    sanitize_detail,
    validate_command,
)

DEFAULT_BASE_URL = "https://boat.dev/api/v1"
SIZES = ("small", "default", "large", "xlarge")
RetryClass = Literal["safe", "refused", "none"]

_SANDBOX_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{0,63}$")
_OPERATION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{0,79}$")
_CODE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,59}$")
_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,80}$")

READY_STATES = frozenset({"ready", "idle", "running"})
STARTING_STATES = frozenset({"init", "provisioning", "provisioned", "cloning"})
MAX_STDIN_BYTES = 5 * 1024 * 1024
RELEASE_CHUNK_BYTES = 3 * 1024 * 1024  # base64 must stay under Boat's 5 MB stdin limit
MAX_RELEASE_BYTES = 64 * 1024 * 1024


# --------------------------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ReleaseBundle:
    """The pinned runtime tarball built by `npm run pack:release` in runtime/managed-agent."""

    path: Path
    version: str
    sha256: str

    def __post_init__(self) -> None:
        if not _VERSION_RE.match(self.version):
            raise ValueError("release version must be x.y.z")
        if not _SHA256_RE.match(self.sha256):
            raise ValueError("release sha256 must be 64 lowercase hex characters")


@dataclass(frozen=True)
class BoatConfig:
    api_key: str = field(repr=False)
    base_url: str = DEFAULT_BASE_URL
    org: str | None = None
    size: str = "small"
    ttl_seconds: int | None = None  # App default is always-on. The live test can use a bounded trial VM.
    name_prefix: str = "demarly"
    network: dict[str, Any] | None = None  # operator-supplied Boat network policy, sent verbatim
    agentctl: str = "/usr/local/bin/demarly-agentctl"
    # Boat's default user cannot access the daemon's private Unix socket. Commands still use
    # the fixed, validated agentctl protocol and the daemon/model run as a separate unprivileged user.
    command_user: str = "root"
    command_timeout: int = 30
    install_timeout: int = 300
    release: ReleaseBundle | None = None
    max_attempts: int = 4
    max_auto_wait: float = 10.0
    request_timeout: float = 60.0

    def __post_init__(self) -> None:
        if not self.api_key:
            raise ValueError("a Boat API key is required")
        endpoint = httpx.URL(self.base_url)
        if endpoint.scheme != "https" or not endpoint.host or endpoint.userinfo or endpoint.query or endpoint.fragment:
            raise ValueError("DEMARLY_BOAT_BASE_URL requires HTTPS without credentials, query or fragment")
        if self.size not in SIZES:
            raise ValueError(f"size must be one of {', '.join(SIZES)}")
        if self.ttl_seconds is not None and not 60 <= self.ttl_seconds <= 7200:
            raise ValueError("A bounded test sandbox TTL must be 60 to 7200 seconds.")
        if not re.match(r"^[a-z][a-z0-9-]{0,30}$", self.name_prefix):
            raise ValueError("name_prefix must be a short lowercase slug")
        if not self.agentctl.startswith("/") or not re.match(r"^[A-Za-z0-9/._-]+$", self.agentctl):
            raise ValueError("agentctl must be an absolute path without shell characters")
        if not 1 <= self.command_timeout <= 600 or not 1 <= self.install_timeout <= 600:
            raise ValueError("command timeouts must be 1..600 seconds")

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> BoatConfig:
        """Read ``DEMARLY_BOAT_*`` settings. Raises ValueError when the key is missing."""
        env = dict(os.environ if env is None else env)
        network = env.get("DEMARLY_BOAT_NETWORK_JSON", "").strip()
        release = None
        if env.get("DEMARLY_BOAT_RELEASE_PATH"):
            release = ReleaseBundle(
                path=Path(env["DEMARLY_BOAT_RELEASE_PATH"]),
                version=env.get("DEMARLY_BOAT_RELEASE_VERSION", ""),
                sha256=env.get("DEMARLY_BOAT_RELEASE_SHA256", "").lower(),
            )
        elif env.get("DEMARLY_BOAT_RELEASE_DIR"):
            archives = list(Path(env["DEMARLY_BOAT_RELEASE_DIR"]).glob("demarly-agent-*.tar.gz"))
            if len(archives) != 1:
                raise ValueError("A release directory must contain one managed-agent archive.")
            archive = archives[0]
            checksum_path = archive.with_name(archive.name.removesuffix(".tar.gz") + ".sha256")
            checksum = checksum_path.read_text(encoding="utf-8").split()
            release = ReleaseBundle(
                path=archive,
                version=archive.name.removeprefix("demarly-agent-").removesuffix(".tar.gz"),
                sha256=checksum[0].lower() if checksum else "",
            )
        return cls(
            api_key=env.get("DEMARLY_BOAT_API_KEY", ""),
            base_url=env.get("DEMARLY_BOAT_BASE_URL", "") or DEFAULT_BASE_URL,
            org=env.get("DEMARLY_BOAT_ORG") or None,
            size=env.get("DEMARLY_BOAT_SIZE", "") or "small",
            network=json.loads(network) if network else None,
            release=release,
        )


# --------------------------------------------------------------------------------------------
# Error classification
# --------------------------------------------------------------------------------------------


def _retry_after(response: httpx.Response, body: dict[str, Any]) -> float | None:
    raw = response.headers.get("retry-after")
    for candidate in (raw, body.get("retryAfterSeconds"), body.get("retryAfter")):
        if candidate is None:
            continue
        try:
            value = float(candidate)
        except (TypeError, ValueError):
            continue
        if value >= 0:
            return min(value, 86_400.0)
    return None


def _body(response: httpx.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def classify_response(response: httpx.Response, *, what: str) -> ProviderError:
    """Turn a non-2xx Boat response into a sanitized ProviderError."""
    status = response.status_code
    body = _body(response)
    error = body.get("error") if isinstance(body.get("error"), dict) else {}
    raw_code = error.get("code") or body.get("code") or ""
    boat_code = raw_code if isinstance(raw_code, str) and _CODE_RE.match(raw_code) else ""
    request_id = body.get("requestId") or response.headers.get("x-request-id") or ""
    request_id = request_id if isinstance(request_id, str) and _REQUEST_ID_RE.match(request_id) else ""
    details = error.get("details") if isinstance(error.get("details"), dict) else {}
    message = error.get("message") or body.get("message") or ""
    retry_after = _retry_after(response, body)
    detail = f"{what} -> {status}{' ' + boat_code if boat_code else ''}{' request ' + request_id if request_id else ''}"

    def err(code: str, *, retryable: bool = False, ambiguous: bool = False, wait: float | None = None) -> ProviderError:
        return ProviderError(code, detail, retryable=retryable, ambiguous=ambiguous, retry_after=wait, status=status)

    if status == 400:
        if boat_code == "trial_auto_stop_required":
            return err("trial_auto_stop_required")
        return err("invalid_request")
    if status == 401:
        return err("auth_failed")
    if status == 402:
        return err("billing_required")
    if status == 403:
        return err("forbidden")
    if status == 404:
        return err("sandbox_missing")
    if status == 409:
        if boat_code == "idempotency_in_progress":
            return err("idempotency_in_progress", retryable=True, wait=retry_after or 2.0)
        if boat_code == "idempotency_key_reused":
            return err("idempotency_conflict")
        if boat_code == "sandbox_stopping":
            return err("sandbox_stopping", retryable=True, wait=retry_after or 5.0)
        if boat_code in ("sandbox_starting", "boat_starting"):
            return err("sandbox_starting", retryable=True, wait=retry_after or 3.0)
        if boat_code == "sandbox_not_ready":
            return err("sandbox_not_ready")
        return err("conflict")
    if status == 429:
        code = "limit_reached" if boat_code == "limit_reached" else "rate_limited"
        return err(code, retryable=True, wait=retry_after if retry_after is not None else 5.0)
    if status == 502 and boat_code in ("sandbox_direct_failed", "boat_direct_failed"):
        wait = 2.0 if message == "sandbox_restoring" else retry_after
        return err("sandbox_unreachable", retryable=bool(details.get("retryable")), ambiguous=True, wait=wait)
    if status == 503:
        return err("provider_unavailable", retryable=True, wait=retry_after or 5.0)
    if status >= 500:
        return err("provider_error", retryable=True, ambiguous=True, wait=retry_after)
    return err("unexpected_status", ambiguous=True)


def classify_transport(exc: httpx.HTTPError, *, what: str) -> ProviderError:
    # A connect failure means the request never left; anything later may have been applied.
    sent = not isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout))
    return ProviderError("network_error", f"{what} -> {type(exc).__name__}", retryable=True, ambiguous=sent)


# --------------------------------------------------------------------------------------------
# Client
# --------------------------------------------------------------------------------------------


class _Gate:
    """Shared back-off: after a 429/503 with a wait, every request on this client waits."""

    def __init__(self, clock: Callable[[], float], sleep: Callable[[float], Awaitable[None]]) -> None:
        self._until = 0.0
        self._clock = clock
        self._sleep = sleep

    def block(self, seconds: float) -> None:
        self._until = max(self._until, self._clock() + seconds)

    async def wait(self) -> None:
        delay = self._until - self._clock()
        if delay > 0:
            await self._sleep(delay)


def _check_sandbox_id(sandbox_id: str) -> str:
    if not isinstance(sandbox_id, str) or not _SANDBOX_ID_RE.match(sandbox_id):
        raise ProviderError("invalid_request", "sandbox ID is not valid")
    return sandbox_id


class BoatClient:
    """Thin async client for the Boat endpoints managed agents need."""

    def __init__(
        self,
        config: BoatConfig,
        *,
        http: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        rand: Callable[[], float] = random.random,
    ) -> None:
        self.config = config
        self._http = http or httpx.AsyncClient(timeout=config.request_timeout, follow_redirects=False, trust_env=False)
        self._owns_http = http is None
        self._sleep = sleep
        self._rand = rand
        self._gate = _Gate(clock, sleep)

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self.config.api_key}", "Accept": "application/json"}
        if extra:
            headers.update(extra)
        return headers

    async def request(
        self,
        method: str,
        path: str,
        *,
        what: str,
        retry: RetryClass,
        json_body: Any = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> tuple[int, dict[str, Any]]:
        url = self.config.base_url.rstrip("/") + path
        attempt = 0
        while True:
            attempt += 1
            await self._gate.wait()
            try:
                response = await self._http.request(
                    method,
                    url,
                    json=json_body,
                    headers=self._headers(headers),
                    timeout=timeout or self.config.request_timeout,
                )
            except httpx.HTTPError as exc:
                error = classify_transport(exc, what=what)
            else:
                if 200 <= response.status_code < 300:
                    body = _body(response)
                    if body.get("ok") is False:
                        raise ProviderError(
                            "protocol_error", f"{what} -> ok:false on {response.status_code}", ambiguous=True
                        )
                    return response.status_code, body
                error = classify_response(response, what=what)
                if error.retry_after and response.status_code in (429, 503):
                    self._gate.block(min(error.retry_after, self.config.max_auto_wait))

            may_retry = error.retryable and (retry == "safe" or (retry == "refused" and not error.ambiguous))
            too_long = error.retry_after is not None and error.retry_after > self.config.max_auto_wait
            if not may_retry or too_long or attempt >= self.config.max_attempts:
                raise error
            await self._sleep(self._backoff(attempt, error.retry_after))

    def _backoff(self, attempt: int, retry_after: float | None) -> float:
        if retry_after is not None:
            return retry_after + self._rand() * 0.25
        return min(8.0, 0.5 * 2 ** (attempt - 1)) * (0.5 + self._rand() / 2)

    # -- endpoints -----------------------------------------------------------------------------

    def create_body(self, *, request_key: str, agent_id: UUID) -> dict[str, Any]:
        """Deterministic for a given key, agent and config, so a replay matches byte for byte."""
        tag = hashlib.sha256(request_key.encode("utf-8")).hexdigest()[:8]
        body: dict[str, Any] = {
            "type": self.config.size,
            "noEnv": True,
            "ttlSeconds": self.config.ttl_seconds,
            "name": f"{self.config.name_prefix}-{agent_id.hex[:12]}-{tag}",
        }
        if self.config.org:
            body["org"] = self.config.org
        if self.config.network is not None:
            body["network"] = self.config.network
        return body

    async def create_sandbox(self, *, request_key: str, agent_id: UUID) -> dict[str, Any]:
        if not request_key or len(request_key) > MAX_KEY_LENGTH:
            raise ProviderError("invalid_request", "request_key must be 1..200 characters")
        idem = "demarly-" + hashlib.sha256(request_key.encode("utf-8")).hexdigest()
        _, body = await self.request(
            "POST",
            "/sandboxes",
            what="create sandbox",
            retry="safe",
            json_body=self.create_body(request_key=request_key, agent_id=agent_id),
            headers={"Idempotency-Key": idem},
        )
        sandbox = body.get("sandbox")
        sandbox_id = sandbox.get("id") if isinstance(sandbox, dict) else None
        if not isinstance(sandbox_id, str) or not _SANDBOX_ID_RE.match(sandbox_id):
            raise ProviderError("protocol_error", "create sandbox -> response had no valid sandbox id", ambiguous=True)
        return sandbox

    async def get_sandbox(self, sandbox_id: str) -> dict[str, Any] | None:
        sid = _check_sandbox_id(sandbox_id)
        try:
            _, body = await self.request("GET", f"/sandboxes/{sid}", what="get sandbox", retry="safe")
        except ProviderError as exc:
            if exc.code == "sandbox_missing":
                return None
            raise
        sandbox = body.get("sandbox")
        if not isinstance(sandbox, dict) or not isinstance(sandbox.get("state"), str):
            raise ProviderError("protocol_error", "get sandbox -> response had no state")
        return sandbox

    async def stop_sandbox(self, sandbox_id: str) -> dict[str, Any]:
        sid = _check_sandbox_id(sandbox_id)
        # Boat returns the same stop operation while one is pending, so a retry is safe.
        _, body = await self.request("POST", f"/sandboxes/{sid}/stop", what="stop sandbox", retry="safe", json_body={})
        return body

    async def resume_sandbox(self, sandbox_id: str) -> dict[str, Any]:
        sid = _check_sandbox_id(sandbox_id)
        _, body = await self.request(
            "POST",
            f"/sandboxes/{sid}/resume",
            what="resume sandbox",
            retry="refused",
            json_body={"ttlSeconds": self.config.ttl_seconds},
        )
        return body

    async def delete_sandbox(self, sandbox_id: str) -> dict[str, Any] | None:
        """Request permanent deletion. Returns the deletion operation, or None when already gone."""
        sid = _check_sandbox_id(sandbox_id)
        try:
            _, body = await self.request(
                "DELETE",
                f"/sandboxes/{sid}",
                what="delete sandbox",
                retry="refused",
                headers={"X-Ascii-Confirm-Delete": sid},
            )
        except ProviderError as exc:
            if exc.code == "sandbox_missing":
                return None
            raise
        operation = body.get("operation")
        if not isinstance(operation, dict) or not _OPERATION_ID_RE.match(str(operation.get("id", ""))):
            raise ProviderError("protocol_error", "delete sandbox -> response had no operation", ambiguous=True)
        return operation

    async def get_deletion(self, operation_id: str) -> dict[str, Any]:
        if not _OPERATION_ID_RE.match(operation_id):
            raise ProviderError("invalid_request", "operation ID is not valid")
        _, body = await self.request("GET", f"/deletion-operations/{operation_id}", what="get deletion", retry="safe")
        operation = body.get("operation")
        if not isinstance(operation, dict) or not isinstance(operation.get("status"), str):
            raise ProviderError("protocol_error", "get deletion -> response had no status")
        return operation

    async def run_command(
        self, sandbox_id: str, *, command: str, stdin: str, timeout: int, user: str | None = None
    ) -> dict[str, Any]:
        sid = _check_sandbox_id(sandbox_id)
        if len(stdin.encode("utf-8")) > MAX_STDIN_BYTES:
            raise ProviderError("invalid_payload", "command input is too large")
        body: dict[str, Any] = {"command": command, "stdin": stdin, "timeoutSeconds": timeout}
        if user:
            body["user"] = user
        # Only refusals retry here. A 502 or timeout may have run the command: the caller's
        # operation is idempotent by design and decides whether to repeat it.
        _, result = await self.request(
            "POST",
            f"/sandboxes/{sid}/commands",
            what="run command",
            retry="refused",
            json_body=body,
            timeout=timeout + 30,
        )
        if result.get("type") not in (None, "command.finished"):
            raise ProviderError("protocol_error", "run command -> unexpected response type", ambiguous=True)
        if result.get("timedOut"):
            raise ProviderError("command_timeout", "run command -> timed out", retryable=True, ambiguous=True)
        return result


# --------------------------------------------------------------------------------------------
# Result validation (VM output is untrusted)
# --------------------------------------------------------------------------------------------

_EVENT_KINDS = frozenset({"assistant", "result", "cancelled", "failed"})
_RUN_STATES = frozenset({"unknown", "running", "done", "cancelled", "failed"})


def _bad(what: str) -> ProviderError:
    return ProviderError("protocol_error", f"runtime returned an invalid {what}", retryable=True)


def validate_result(operation: str, payload: dict, result: Any) -> dict:
    if not isinstance(result, dict):
        raise _bad(f"{operation} result")
    if operation == "health":
        if not isinstance(result.get("ready"), bool):
            raise _bad("health result")
        clean: dict[str, Any] = {"ready": result["ready"]}
        if isinstance(result.get("protocol"), int):
            clean["protocol"] = result["protocol"]
        for key in ("runtime_version", "engine", "reason"):
            if isinstance(result.get(key), str):
                clean[key] = sanitize_detail(result[key], limit=60)
        if isinstance(result.get("agent_id"), str):
            try:
                clean["agent_id"] = str(UUID(result["agent_id"]))
            except ValueError as exc:
                raise _bad("runtime identity") from exc
        if isinstance(result.get("active_runs"), int):
            clean["active_runs"] = result["active_runs"]
        return clean
    if operation == "start_run":
        if result.get("run_id") != payload["run_id"] or not isinstance(result.get("session_id"), str):
            raise _bad("start_run result")
        return {"run_id": result["run_id"], "session_id": result["session_id"]}
    if operation == "read_run_events":
        found, state, events = result.get("found"), result.get("state"), result.get("events")
        if not isinstance(found, bool) or state not in _RUN_STATES or not isinstance(events, list):
            raise _bad("read_run_events result")
        if len(events) > MAX_EVENTS_PER_PAGE:
            raise _bad("event page size")
        clean_events = []
        last = payload["after_seq"]
        for event in events:
            if not isinstance(event, dict):
                raise _bad("event")
            seq, kind, text = event.get("seq"), event.get("kind"), event.get("text")
            if isinstance(seq, bool) or not isinstance(seq, int) or seq <= last or kind not in _EVENT_KINDS:
                raise _bad("event")
            item: dict[str, Any] = {"seq": seq, "kind": kind}
            if text is not None:
                if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_INPUT_BYTES * 4:
                    raise _bad("event text")
                item["text"] = text
            clean_events.append(item)
            last = seq
        return {"found": found, "events": clean_events, "state": state}
    if operation == "cancel_run":
        if not isinstance(result.get("confirmed"), bool):
            raise _bad("cancel_run result")
        return {"confirmed": result["confirmed"]}
    if operation == "drain":
        if result.get("draining") is not True or not isinstance(result.get("active_runs"), int):
            raise _bad("drain result")
        return {"draining": True, "active_runs": result["active_runs"]}
    raise ProviderError("unsupported_operation", operation)


def parse_envelope(command_result: dict[str, Any]) -> Any:
    """Read agentctl's one-line JSON reply from a finished Boat command."""
    if command_result.get("stdoutTruncated"):
        raise ProviderError("protocol_error", "runtime reply was truncated", retryable=True)
    stdout = command_result.get("stdout")
    exit_code = command_result.get("exitCode")
    lines = [line for line in stdout.splitlines() if line.strip()] if isinstance(stdout, str) else []
    envelope: Any = None
    if lines:
        try:
            envelope = json.loads(lines[-1])
        except ValueError:
            envelope = None
    if not isinstance(envelope, dict) or envelope.get("v") != RUNTIME_PROTOCOL:
        if exit_code in (126, 127):
            raise ProviderError("runtime_not_installed", f"agentctl exit {exit_code}", retryable=True)
        raise ProviderError(
            "protocol_error", f"runtime reply was not a protocol envelope (exit {exit_code})", retryable=True
        )
    if envelope.get("ok") is True:
        return envelope.get("result")
    error = envelope.get("error") if isinstance(envelope.get("error"), dict) else {}
    code = (
        error.get("code") if isinstance(error.get("code"), str) and _CODE_RE.match(error["code"]) else "runtime_error"
    )
    retryable = error.get("retryable") is True
    ambiguous = code in ("runtime_timeout", "protocol_error")
    raise ProviderError(code, f"runtime refused: {code}", retryable=retryable, ambiguous=ambiguous)


# --------------------------------------------------------------------------------------------
# Durable deletion ledger (so "deleting" survives an API restart)
# --------------------------------------------------------------------------------------------


class DeletionLedger(Protocol):
    async def get(self, sandbox_id: str) -> tuple[str | None, bool] | None: ...

    async def record(self, sandbox_id: str, operation_id: str | None, completed: bool) -> None: ...


class _DeletionLedger:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _conn(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=30.0, isolation_level=None)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS deletions (sandbox_id TEXT PRIMARY KEY, operation_id TEXT,"
            " completed INTEGER NOT NULL DEFAULT 0, requested_at REAL NOT NULL)"
        )
        return conn

    def _do(self, sql: str, args: tuple) -> list[tuple]:
        conn = self._conn()
        try:
            return conn.execute(sql, args).fetchall()
        finally:
            conn.close()

    async def get(self, sandbox_id: str) -> tuple[str | None, bool] | None:
        rows = await asyncio.to_thread(
            self._do, "SELECT operation_id, completed FROM deletions WHERE sandbox_id = ?", (sandbox_id,)
        )
        return (rows[0][0], bool(rows[0][1])) if rows else None

    async def record(self, sandbox_id: str, operation_id: str | None, completed: bool) -> None:
        await asyncio.to_thread(
            self._do,
            "INSERT INTO deletions (sandbox_id, operation_id, completed, requested_at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT (sandbox_id) DO UPDATE SET operation_id = COALESCE(excluded.operation_id,"
            " deletions.operation_id), completed = MAX(deletions.completed, excluded.completed)",
            (sandbox_id, operation_id, int(completed), time.time()),
        )


# --------------------------------------------------------------------------------------------
# Provider
# --------------------------------------------------------------------------------------------

_INSTALL_SCRIPT = (
    "set -eu; umask 077; d=$(mktemp -d); trap 'rm -rf \"$d\"' EXIT; "
    '{read_archive} > "$d/r.tgz"; '
    'echo "{sha}  $d/r.tgz" | sha256sum -c - >/dev/null; '
    'mkdir "$d/x"; tar -xzf "$d/r.tgz" -C "$d/x"; '
    'sh "$d/x/deploy/install.sh" --from "$d/x" --version {version} --sha256 {sha}{cleanup}'
)

_STAGE_CHUNK = (
    "set -eu; umask 077; install -d -m 0700 {directory}; "
    "part=$(mktemp {directory}/.chunk.XXXXXX); trap 'rm -f \"$part\"' EXIT; "
    'base64 -d > "$part"; mv -f -- "$part" {directory}/{index}'
)


async def stage_chunks(client: BoatClient, sandbox_id: str, directory: str, data: bytes, *, error_code: str) -> None:
    """Upload `data` as bounded, replayable root-owned chunks `{directory}/0000`, `0001`, ... for a
    later script to join and verify. `directory` must be a fixed path, never caller text."""
    for offset in range(0, len(data), RELEASE_CHUNK_BYTES):
        script = _STAGE_CHUNK.format(directory=directory, index=f"{offset // RELEASE_CHUNK_BYTES:04d}")
        chunk = base64.b64encode(data[offset : offset + RELEASE_CHUNK_BYTES]).decode("ascii")
        result = await client.run_command(
            sandbox_id, command=f"sh -c {shlex.quote(script)}", stdin=chunk, timeout=60, user="root"
        )
        if result.get("exitCode") != 0:
            raise ProviderError(error_code, retryable=True)


_WRITE_ENGINE_ENV = (
    "set -eu; umask 077; install -d -m 0700 /etc/demarly-agent; "
    "file=$(mktemp /etc/demarly-agent/agent.env.XXXXXX); trap 'rm -f \"$file\"' EXIT; "
    'cat > "$file"; chown root:root "$file"; chmod 0600 "$file"; '
    'mv -f "$file" /etc/demarly-agent/agent.env'
)


class BoatProvider:
    """`ManagedProvider` on Boat. See the module docstring for its verification status."""

    name = "boat"

    def __init__(
        self,
        client: BoatClient,
        *,
        ledger_path: Path | None = None,
        ledger: DeletionLedger | None = None,
        model_api_key: str | None = None,
    ) -> None:
        if ledger is None:
            if ledger_path is None:
                raise ValueError("A durable deletion ledger is required.")
            ledger = _DeletionLedger(ledger_path)
        self.client = client
        self.config = client.config
        self.ledger = ledger
        self._model_api_key = model_api_key

    async def create(self, *, request_key: str, agent_id: UUID) -> str:
        sandbox = await self.client.create_sandbox(request_key=request_key, agent_id=UUID(str(agent_id)))
        return sandbox["id"]

    async def status(self, sandbox_id: str) -> str:
        _check_sandbox_id(sandbox_id)
        pending = await self.ledger.get(sandbox_id)
        if pending is not None:
            operation_id, completed = pending
            if completed:
                return "missing"
            if operation_id:
                operation = await self.client.get_deletion(operation_id)
                if operation["status"] == "completed":
                    await self.ledger.record(sandbox_id, operation_id, True)
                    return "missing"
                return "deleting"
        sandbox = await self.client.get_sandbox(sandbox_id)
        if sandbox is None:
            return "missing"
        state = sandbox["state"]
        if state in READY_STATES:
            return "ready"
        if state in STARTING_STATES or state == "archiving":
            return "provisioning"  # transitional: not routable, not yet stopped
        if state == "archived":
            stop = sandbox.get("stop")
            if isinstance(stop, dict) and stop.get("status") in ("pending", "failing"):
                return "provisioning"
            return "stopped"
        if state == "cancelled":
            return "missing"
        if state == "error":
            raise ProviderError("sandbox_failed", "sandbox reported an error state")
        raise ProviderError("protocol_error", "sandbox reported an unknown state")

    async def _health(self, sandbox_id: str) -> dict | None:
        try:
            return await self.command(sandbox_id, "health", {})
        except ProviderError as exc:
            if exc.code in ("runtime_not_installed", "runtime_unreachable", "protocol_error"):
                return None
            raise

    def _matches_release(self, health: dict | None, agent_id: UUID | None = None) -> bool:
        if not health or health.get("protocol") != RUNTIME_PROTOCOL or health.get("ready") is not True:
            return False
        if agent_id is not None and (health.get("agent_id") != str(agent_id) or health.get("engine") != "pi"):
            return False
        return self.config.release is None or health.get("runtime_version") == self.config.release.version

    async def upgrade_for_model(self, sandbox_id: str, agent_id: UUID) -> bool:
        """Replace an older, bound runtime after it rejected a model before accepting the run."""
        release = self.config.release
        if release is None:
            return False
        health = await self._health(sandbox_id)
        if (
            not health
            or health.get("ready") is not True
            or health.get("protocol") != RUNTIME_PROTOCOL
            or health.get("agent_id") != str(agent_id)
            or health.get("engine") != "pi"
        ):
            return False
        version = health.get("runtime_version", "")
        if not isinstance(version, str) or not _VERSION_RE.fullmatch(version):
            return False
        if tuple(map(int, version.split("."))) >= tuple(map(int, release.version.split("."))):
            return False
        await self.prepare(sandbox_id, agent_id=agent_id)
        return True

    async def prepare(self, sandbox_id: str, *, agent_id: UUID | None = None) -> None:
        sandbox = await self.client.get_sandbox(sandbox_id)
        if sandbox is None:
            raise ProviderError("sandbox_missing", "sandbox does not exist", status=404)
        if sandbox["state"] not in READY_STATES:
            raise ProviderError("sandbox_not_ready", "sandbox is not ready", retryable=True)
        if "ttlSeconds" in sandbox and sandbox["ttlSeconds"] != self.config.ttl_seconds:
            raise ProviderError("policy_mismatch", "sandbox returned an unexpected auto-stop TTL")
        if self._model_api_key is not None and agent_id is None:
            raise ProviderError("managed_binding_missing")
        if self._model_api_key is not None:
            await self._verify_private_network(sandbox_id)
        if self._matches_release(await self._health(sandbox_id), agent_id):
            return
        release = self.config.release
        if release is None:
            raise ProviderError("runtime_not_installed", "no runtime release is configured")
        data = await asyncio.to_thread(release.path.read_bytes)
        if len(data) > MAX_RELEASE_BYTES:
            raise ProviderError("invalid_release", "runtime release is too large to upload")
        if hashlib.sha256(data).hexdigest() != release.sha256:
            raise ProviderError("invalid_release", "runtime release digest does not match")
        if self._model_api_key is not None:
            await self._configure_pi(sandbox_id, agent_id)
        if len(data) > RELEASE_CHUNK_BYTES:
            directory = await self._stage_release(sandbox_id, release.sha256, data)
            archive, cleanup, stdin = f"cat {directory}/[0-9][0-9][0-9][0-9]", f"; rm -rf -- {directory}", ""
        else:
            archive, cleanup, stdin = "base64 -d", "", base64.b64encode(data).decode("ascii")
        script = _INSTALL_SCRIPT.format(
            sha=release.sha256, version=release.version, read_archive=archive, cleanup=cleanup
        )
        result = await self.client.run_command(
            sandbox_id,
            command=f"sh -c {shlex.quote(script)}",
            stdin=stdin,
            timeout=self.config.install_timeout,
            user="root",
        )
        if result.get("exitCode") != 0:
            raise ProviderError("install_failed", f"install exited {result.get('exitCode')}", retryable=True)
        if not self._matches_release(await self._health(sandbox_id), agent_id):
            raise ProviderError(
                "runtime_version_mismatch", "runtime did not report the installed release", retryable=True
            )

    async def _stage_release(self, sandbox_id: str, sha256: str, data: bytes) -> str:
        directory = f"/opt/demarly-agent/bootstrap/{sha256}"
        await stage_chunks(self.client, sandbox_id, directory, data, error_code="release_upload_failed")
        return directory

    async def _configure_pi(self, sandbox_id: str, agent_id: UUID | None) -> None:
        key = self._model_api_key
        if not key or not re.fullmatch(r"[A-Za-z0-9_-]{12,512}", key) or agent_id is None:
            raise ProviderError("invalid_runtime_configuration")
        env = {
            "DEMARLY_AGENT_ENGINE": "pi",
            "DEMARLY_AGENT_ID": str(agent_id),
            "DEMARLY_AGENT_MODELS": "auto",
            "OPENROUTER_API_KEY": key,
        }
        response = await self.client.run_command(
            sandbox_id,
            command=f"sh -c {shlex.quote(_WRITE_ENGINE_ENV)}",
            stdin="\n".join(f"{name}={value}" for name, value in env.items()) + "\n",
            timeout=30,
            user="root",
        )
        if response.get("exitCode") != 0:
            raise ProviderError("runtime_configuration_failed", retryable=True)

    async def _verify_private_network(self, sandbox_id: str) -> None:
        sid = _check_sandbox_id(sandbox_id)
        _, body = await self.client.request(
            "GET", f"/sandboxes/{sid}/network?include=inboundAllow", what="verify network", retry="safe"
        )
        network = body.get("network")
        expected = self.config.network or {}
        if not isinstance(network, dict):
            raise ProviderError("protocol_error", "network status is missing", retryable=True)
        allowed = network.get("allow")
        if (
            network.get("inbound") != "boat-only"
            or network.get("mode") != "allow"
            or network.get("inboundAllow")
            or not isinstance(allowed, list)
            or sorted(str(host) for host in allowed) != sorted(expected.get("allow", []))
        ):
            raise ProviderError("policy_mismatch", "Boat did not apply the configured private network")
        if network.get("status") != "enforced":
            raise ProviderError("network_not_enforced", retryable=True)

    async def start(self, sandbox_id: str) -> None:
        sandbox = await self.client.get_sandbox(sandbox_id)
        if sandbox is None:
            raise ProviderError("sandbox_missing", "sandbox does not exist", status=404)
        if sandbox["state"] in READY_STATES or sandbox["state"] in STARTING_STATES:
            return
        await self.client.resume_sandbox(sandbox_id)

    async def stop(self, sandbox_id: str) -> None:
        await self.client.stop_sandbox(sandbox_id)

    async def delete(self, sandbox_id: str) -> None:
        _check_sandbox_id(sandbox_id)
        pending = await self.ledger.get(sandbox_id)
        if pending is not None and (pending[1] or pending[0]):
            return
        operation = await self.client.delete_sandbox(sandbox_id)
        if operation is None:
            await self.ledger.record(sandbox_id, None, True)
            return
        await self.ledger.record(sandbox_id, operation["id"], operation.get("status") == "completed")

    async def command(self, sandbox_id: str, operation: str, payload: dict) -> dict:
        clean = validate_command(operation, payload)
        stdin = json.dumps({"v": RUNTIME_PROTOCOL, "op": operation, "payload": clean}, separators=(",", ":"))
        result = await self.client.run_command(
            sandbox_id,
            command=self.config.agentctl,
            stdin=stdin,
            timeout=self.config.command_timeout,
            user=self.config.command_user,
        )
        return validate_result(operation, clean, parse_envelope(result))
