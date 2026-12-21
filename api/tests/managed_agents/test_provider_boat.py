"""Boat REST transport against `httpx.MockTransport` (no network, no Boat account)."""

from __future__ import annotations

import base64
import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest

from demarly.config import get_settings
from demarly.features.managed_agents.boat import (
    RELEASE_CHUNK_BYTES,
    BoatClient,
    BoatConfig,
    BoatProvider,
    ReleaseBundle,
    classify_response,
    parse_envelope,
    validate_result,
)
from demarly.features.managed_agents.provider import ManagedProvider, ProviderError

KEY = "boat_test_0123456789abcdefSECRET"
BASE = "https://boat.example/api/v1"
SID = "bx_abc12345"


@pytest.mark.parametrize("url", ["http://boat.example", "https://key@boat.example", "https://boat.example/?token=x"])
def test_boat_endpoint_rejects_insecure_credentials(url):
    with pytest.raises(ValueError, match="requires HTTPS"):
        BoatConfig(api_key=KEY, base_url=url)


def err_body(status: int, code: str, **extra: Any) -> dict:
    return {
        "ok": False,
        "type": "sandbox.error",
        "status": status,
        "code": code,
        "message": f"{code} secret-ish {KEY}",
        "error": {"code": code, "message": "m", "status": status, **extra},
        "requestId": "req_123",
    }


class Boat:
    """A scripted Boat: queue responses per (method, path) and record every request."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.routes: dict[tuple[str, str], list[Callable[[httpx.Request], httpx.Response] | httpx.Response]] = {}

    def on(self, method: str, path: str, *responses: Any) -> None:
        self.routes.setdefault((method, path), []).extend(responses)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix("/api/v1")
        queue = self.routes.get((request.method, path))
        if not queue:
            return httpx.Response(599, json={"unexpected": f"{request.method} {path}"})
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        return item(request) if callable(item) else item

    def calls(self, method: str, path: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == method and r.url.path.removeprefix("/api/v1") == path]


class Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


@pytest.fixture
def boat() -> Boat:
    return Boat()


@pytest.fixture
def sleeps() -> Sleeps:
    return Sleeps()


@pytest.fixture
def ledger_path() -> Path:
    return get_settings().data_dir / "managed_agents_tests" / f"boat-{uuid.uuid4().hex}.sqlite3"


def make_provider(boat: Boat, sleeps: Sleeps, ledger_path: Path, **config: Any) -> tuple[BoatProvider, BoatClient]:
    cfg = BoatConfig(api_key=KEY, base_url=BASE, **config)
    http = httpx.AsyncClient(transport=httpx.MockTransport(boat.handler))
    client = BoatClient(cfg, http=http, sleep=sleeps, clock=lambda: 0.0, rand=lambda: 0.0)
    return BoatProvider(client, ledger_path=ledger_path), client


def created(sandbox_id: str = SID, state: str = "provisioning") -> httpx.Response:
    return httpx.Response(
        202,
        json={
            "ok": True,
            "type": "sandbox.created",
            "status": state,
            "ttlSeconds": None,
            "sandbox": {"id": sandbox_id, "state": state},
        },
    )


def info(state: str, **extra: Any) -> httpx.Response:
    return httpx.Response(
        200, json={"ok": True, "type": "sandbox.info", "sandbox": {"id": SID, "state": state, **extra}}
    )


def finished(stdout: str = "", exit_code: int = 0, **extra: Any) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "ok": True,
            "type": "command.finished",
            "success": exit_code == 0,
            "exitCode": exit_code,
            "stdout": stdout,
            "stderr": "",
            "stdoutTruncated": False,
            "timedOut": False,
            **extra,
        },
    )


def envelope(result: Any = None, *, error: dict | None = None) -> str:
    body = {"v": 1, "ok": error is None}
    body["error" if error else "result"] = error or result
    return json.dumps(body) + "\n"


# --- create -----------------------------------------------------------------------------------


async def test_create_sends_always_on_no_env_body_with_stable_idempotency_key(
    boat: Boat, sleeps: Sleeps, ledger_path: Path
) -> None:
    provider, _ = make_provider(boat, sleeps, ledger_path, org="org_1", network={"inbound": "boat-only"})
    assert isinstance(provider, ManagedProvider)
    agent = uuid4()
    boat.on("POST", "/sandboxes", created())
    assert await provider.create(request_key="op-1", agent_id=agent) == SID
    assert await provider.create(request_key="op-1", agent_id=agent) == SID
    first, second = boat.calls("POST", "/sandboxes")
    assert first.headers["Idempotency-Key"] == second.headers["Idempotency-Key"]
    assert first.headers["Idempotency-Key"] == "demarly-" + hashlib.sha256(b"op-1").hexdigest()
    assert first.headers["Authorization"] == f"Bearer {KEY}"
    assert first.content == second.content  # byte-identical replay
    body = json.loads(first.content)
    assert body["noEnv"] is True
    assert "ttlSeconds" in body and body["ttlSeconds"] is None
    assert body["type"] == "small" and body["org"] == "org_1" and body["network"] == {"inbound": "boat-only"}
    assert body["name"].startswith(f"demarly-{agent.hex[:12]}-")


async def test_create_retries_lost_ack_and_in_progress_with_the_same_key(
    boat: Boat, sleeps: Sleeps, ledger_path: Path
) -> None:
    provider, _ = make_provider(boat, sleeps, ledger_path)

    def lost(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("lost", request=request)

    boat.on("POST", "/sandboxes", lost, httpx.Response(409, json=err_body(409, "idempotency_in_progress")), created())
    assert await provider.create(request_key="op", agent_id=uuid4()) == SID
    keys = {r.headers["Idempotency-Key"] for r in boat.calls("POST", "/sandboxes")}
    assert len(boat.calls("POST", "/sandboxes")) == 3 and len(keys) == 1
    assert len(sleeps.calls) == 2


@pytest.mark.parametrize(
    ("status", "code", "expected", "retryable"),
    [
        (400, "invalid_json", "invalid_request", False),
        (401, "unauthorized", "auth_failed", False),
        (402, "billing_required", "billing_required", False),
        (403, "api_key_sandbox_forbidden", "forbidden", False),
        (409, "idempotency_key_reused", "idempotency_conflict", False),
    ],
)
async def test_create_refusals_are_classified_and_not_retried(
    boat: Boat, sleeps: Sleeps, ledger_path: Path, status: int, code: str, expected: str, retryable: bool
) -> None:
    provider, _ = make_provider(boat, sleeps, ledger_path)
    boat.on("POST", "/sandboxes", httpx.Response(status, json=err_body(status, code)))
    with pytest.raises(ProviderError) as exc:
        await provider.create(request_key="op", agent_id=uuid4())
    assert exc.value.code == expected and exc.value.retryable is retryable and exc.value.status == status
    assert KEY not in str(exc.value) and "secret-ish" not in str(exc.value)
    assert "req_123" in exc.value.detail
    assert len(boat.calls("POST", "/sandboxes")) == 1


async def test_rate_limit_honors_retry_after_and_gives_up_when_too_long(
    boat: Boat, sleeps: Sleeps, ledger_path: Path
) -> None:
    provider, _ = make_provider(boat, sleeps, ledger_path)
    boat.on(
        "POST",
        "/sandboxes",
        httpx.Response(429, json=err_body(429, "rate_limited"), headers={"Retry-After": "3"}),
        created(),
    )
    assert await provider.create(request_key="op", agent_id=uuid4()) == SID
    assert 3.0 in sleeps.calls

    boat2 = Boat()
    provider2, _ = make_provider(boat2, Sleeps(), ledger_path)
    boat2.on(
        "POST", "/sandboxes", httpx.Response(429, json=err_body(429, "limit_reached"), headers={"Retry-After": "3600"})
    )
    with pytest.raises(ProviderError) as exc:
        await provider2.create(request_key="op", agent_id=uuid4())
    assert exc.value.code == "limit_reached" and exc.value.retryable and exc.value.retry_after == 3600
    assert len(boat2.calls("POST", "/sandboxes")) == 1


async def test_retries_are_bounded(boat: Boat, sleeps: Sleeps, ledger_path: Path) -> None:
    provider, _ = make_provider(boat, sleeps, ledger_path, max_attempts=3)
    boat.on("GET", f"/sandboxes/{SID}", httpx.Response(503, json=err_body(503, "service_unavailable")))
    with pytest.raises(ProviderError) as exc:
        await provider.status(SID)
    assert exc.value.code == "provider_unavailable"
    assert len(boat.calls("GET", f"/sandboxes/{SID}")) == 3


async def test_bad_create_response_is_ambiguous(boat: Boat, sleeps: Sleeps, ledger_path: Path) -> None:
    provider, _ = make_provider(boat, sleeps, ledger_path)
    boat.on("POST", "/sandboxes", httpx.Response(202, json={"ok": True, "sandbox": {"id": "../../x"}}))
    with pytest.raises(ProviderError) as exc:
        await provider.create(request_key="op", agent_id=uuid4())
    assert exc.value.code == "protocol_error" and exc.value.ambiguous


# --- status / lifecycle -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "extra", "expected"),
    [
        ("init", {}, "provisioning"),
        ("provisioned", {}, "provisioning"),
        ("ready", {}, "ready"),
        ("idle", {}, "ready"),
        ("running", {}, "ready"),
        ("archiving", {}, "provisioning"),
        ("archived", {"stop": {"status": "pending"}}, "provisioning"),
        ("archived", {"stop": {"status": "completed"}}, "stopped"),
        ("archived", {}, "stopped"),
        ("cancelled", {}, "missing"),
    ],
)
async def test_status_mapping(
    boat: Boat, sleeps: Sleeps, ledger_path: Path, state: str, extra: dict, expected: str
) -> None:
    provider, _ = make_provider(boat, sleeps, ledger_path)
    boat.on("GET", f"/sandboxes/{SID}", info(state, **extra))
    assert await provider.status(SID) == expected


async def test_status_missing_error_and_bad_ids(boat: Boat, sleeps: Sleeps, ledger_path: Path) -> None:
    provider, _ = make_provider(boat, sleeps, ledger_path)
    boat.on("GET", f"/sandboxes/{SID}", httpx.Response(404, json=err_body(404, "not_found")))
    assert await provider.status(SID) == "missing"
    boat.routes.clear()
    boat.on("GET", f"/sandboxes/{SID}", info("error"))
    with pytest.raises(ProviderError) as exc:
        await provider.status(SID)
    assert exc.value.code == "sandbox_failed"
    for bad in ("../admin", "a/b", "", "x" * 100):
        with pytest.raises(ProviderError) as exc:
            await provider.status(bad)
        assert exc.value.code == "invalid_request"


async def test_stop_and_start(boat: Boat, sleeps: Sleeps, ledger_path: Path) -> None:
    provider, _ = make_provider(boat, sleeps, ledger_path)
    boat.on("POST", f"/sandboxes/{SID}/stop", httpx.Response(202, json={"ok": True, "type": "sandbox.stopping"}))
    await provider.stop(SID)
    boat.on("GET", f"/sandboxes/{SID}", info("archived"))
    boat.on(
        "POST",
        f"/sandboxes/{SID}/resume",
        httpx.Response(409, json=err_body(409, "sandbox_stopping"), headers={"Retry-After": "2"}),
        httpx.Response(202, json={"ok": True, "type": "sandbox.resuming"}),
    )
    await provider.start(SID)
    resumes = boat.calls("POST", f"/sandboxes/{SID}/resume")
    assert len(resumes) == 2 and json.loads(resumes[-1].content) == {"ttlSeconds": None}

    boat.routes[("GET", f"/sandboxes/{SID}")] = [info("ready")]
    await provider.start(SID)  # already running: no resume call
    assert len(boat.calls("POST", f"/sandboxes/{SID}/resume")) == 2


async def test_resume_does_not_retry_ambiguous_failures(boat: Boat, sleeps: Sleeps, ledger_path: Path) -> None:
    provider, _ = make_provider(boat, sleeps, ledger_path)
    boat.on("GET", f"/sandboxes/{SID}", info("archived"))
    boat.on("POST", f"/sandboxes/{SID}/resume", httpx.Response(500, json={}))
    with pytest.raises(ProviderError) as exc:
        await provider.start(SID)
    assert exc.value.code == "provider_error" and exc.value.ambiguous
    assert len(boat.calls("POST", f"/sandboxes/{SID}/resume")) == 1


# --- delete -----------------------------------------------------------------------------------


async def test_delete_confirms_with_header_and_polls_the_operation(
    boat: Boat, sleeps: Sleeps, ledger_path: Path
) -> None:
    provider, client = make_provider(boat, sleeps, ledger_path)
    op_id = "bdop_" + "a" * 32
    boat.on(
        "DELETE",
        f"/sandboxes/{SID}",
        httpx.Response(
            202, json={"ok": True, "type": "deletion.operation", "operation": {"id": op_id, "status": "pending"}}
        ),
    )
    boat.on(
        "GET",
        f"/deletion-operations/{op_id}",
        httpx.Response(200, json={"ok": True, "operation": {"id": op_id, "status": "processing"}}),
        httpx.Response(200, json={"ok": True, "operation": {"id": op_id, "status": "completed"}}),
    )
    await provider.delete(SID)
    (call,) = boat.calls("DELETE", f"/sandboxes/{SID}")
    assert call.headers["X-Ascii-Confirm-Delete"] == SID
    await provider.delete(SID)  # idempotent: no second DELETE
    assert len(boat.calls("DELETE", f"/sandboxes/{SID}")) == 1

    # A restarted API process still knows the deletion is pending.
    restarted = BoatProvider(client, ledger_path=ledger_path)
    assert await restarted.status(SID) == "deleting"
    assert await restarted.status(SID) == "missing"
    assert await restarted.status(SID) == "missing"
    assert len(boat.calls("GET", f"/deletion-operations/{op_id}")) == 2
    assert not boat.calls("GET", f"/sandboxes/{SID}")


async def test_delete_of_missing_sandbox_and_refused_delete(boat: Boat, sleeps: Sleeps, ledger_path: Path) -> None:
    provider, _ = make_provider(boat, sleeps, ledger_path)
    boat.on("DELETE", f"/sandboxes/{SID}", httpx.Response(404, json=err_body(404, "not_found")))
    await provider.delete(SID)
    assert await provider.status(SID) == "missing"

    other = "bx_other999"
    boat.on("DELETE", f"/sandboxes/{other}", httpx.Response(409, json=err_body(409, "confirm_mismatch")))
    with pytest.raises(ProviderError) as exc:
        await provider.delete(other)
    assert exc.value.code == "conflict" and not exc.value.retryable


# --- commands ---------------------------------------------------------------------------------


async def test_command_runs_fixed_agentctl_with_stdin(boat: Boat, sleeps: Sleeps, ledger_path: Path) -> None:
    provider, _ = make_provider(boat, sleeps, ledger_path)
    boat.on("POST", f"/sandboxes/{SID}/commands", finished(envelope({"run_id": "r1", "session_id": "s1"})))
    run = {"run_id": "r1", "session_id": "s1", "model_id": "grok-4", "input": "hi; rm -rf / $(whoami)"}
    assert await provider.command(SID, "start_run", run) == {"run_id": "r1", "session_id": "s1"}
    (call,) = boat.calls("POST", f"/sandboxes/{SID}/commands")
    body = json.loads(call.content)
    assert body["command"] == "/usr/local/bin/demarly-agentctl"  # model input never reaches the command line
    assert json.loads(body["stdin"]) == {"v": 1, "op": "start_run", "payload": run}
    assert body["timeoutSeconds"] == 30


async def test_command_errors(boat: Boat, sleeps: Sleeps, ledger_path: Path) -> None:
    provider, _ = make_provider(boat, sleeps, ledger_path)
    path = f"/sandboxes/{SID}/commands"
    cases: list[tuple[httpx.Response, str, bool, bool]] = [
        (finished(envelope(error={"code": "run_conflict", "retryable": False}), 1), "run_conflict", False, False),
        (finished(envelope(error={"code": "runtime_busy", "retryable": True}), 1), "runtime_busy", True, False),
        (finished(envelope(error={"code": "bad code!", "retryable": False}), 1), "runtime_error", False, False),
        (finished("", 127), "runtime_not_installed", True, False),
        (finished("garbage", 0), "protocol_error", True, False),
        (finished(envelope({"ready": True}), 0, stdoutTruncated=True), "protocol_error", True, False),
        (finished("", None, timedOut=True), "command_timeout", True, True),
        (httpx.Response(409, json=err_body(409, "sandbox_not_ready")), "sandbox_not_ready", False, False),
        (
            httpx.Response(502, json=err_body(502, "sandbox_direct_failed", details={"retryable": True})),
            "sandbox_unreachable",
            True,
            True,
        ),
    ]
    for response, code, retryable, ambiguous in cases:
        boat.routes[("POST", path)] = [response]
        boat.requests.clear()
        with pytest.raises(ProviderError) as exc:
            await provider.command(SID, "health", {})
        assert (exc.value.code, exc.value.retryable, exc.value.ambiguous) == (code, retryable, ambiguous), code
        assert len(boat.calls("POST", path)) == 1, code  # never auto-retried when it may have run


async def test_command_retries_refusals_only(boat: Boat, sleeps: Sleeps, ledger_path: Path) -> None:
    provider, _ = make_provider(boat, sleeps, ledger_path)
    path = f"/sandboxes/{SID}/commands"
    boat.on(
        "POST", path, httpx.Response(409, json=err_body(409, "sandbox_starting")), finished(envelope({"ready": True}))
    )
    assert await provider.command(SID, "health", {}) == {"ready": True}
    assert len(boat.calls("POST", path)) == 2


async def test_command_validates_payload_before_sending(boat: Boat, sleeps: Sleeps, ledger_path: Path) -> None:
    provider, _ = make_provider(boat, sleeps, ledger_path)
    with pytest.raises(ProviderError) as exc:
        await provider.command(SID, "shell", {"cmd": "id"})
    assert exc.value.code == "unsupported_operation"
    assert not boat.requests


def test_untrusted_results_are_validated() -> None:
    read = {"run_id": "r", "after_seq": 2}
    good = {"found": True, "state": "running", "events": [{"seq": 3, "kind": "assistant", "text": "a", "extra": 1}]}
    assert validate_result("read_run_events", read, good) == {
        "found": True,
        "state": "running",
        "events": [{"seq": 3, "kind": "assistant", "text": "a"}],
    }
    bad_results = [
        {"found": True, "state": "weird", "events": []},
        {"found": True, "state": "running", "events": [{"seq": 2, "kind": "assistant"}]},  # not after cursor
        {"found": True, "state": "running", "events": [{"seq": 3, "kind": "tool"}]},
        {"found": True, "state": "running", "events": [{"seq": 4, "kind": "result"}, {"seq": 4, "kind": "result"}]},
        {"found": "yes", "state": "running", "events": []},
        {"found": True, "state": "running", "events": [{"seq": n, "kind": "assistant"} for n in range(3, 105)]},
    ]
    for bad in bad_results:
        with pytest.raises(ProviderError):
            validate_result("read_run_events", read, bad)
    with pytest.raises(ProviderError):
        validate_result("start_run", {"run_id": "r"}, {"run_id": "other", "session_id": "s"})
    with pytest.raises(ProviderError):
        validate_result("cancel_run", {"run_id": "r"}, {"confirmed": "yes"})
    with pytest.raises(ProviderError):
        parse_envelope({"stdout": json.dumps({"v": 2, "ok": True}), "exitCode": 0})


def test_classify_never_leaks_body_text() -> None:
    response = httpx.Response(401, json=err_body(401, "unauthorized"), request=httpx.Request("GET", BASE))
    err = classify_response(response, what="get sandbox")
    assert err.code == "auth_failed"
    assert KEY not in repr(err.detail) and "secret-ish" not in err.detail


async def test_transport_errors(boat: Boat, sleeps: Sleeps, ledger_path: Path) -> None:
    provider, _ = make_provider(boat, sleeps, ledger_path, max_attempts=2)

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    boat.on("POST", f"/sandboxes/{SID}/commands", refuse)
    with pytest.raises(ProviderError) as exc:
        await provider.command(SID, "health", {})
    assert exc.value.code == "network_error" and exc.value.retryable and not exc.value.ambiguous
    assert len(boat.calls("POST", f"/sandboxes/{SID}/commands")) == 2  # never sent, so retried


# --- prepare ----------------------------------------------------------------------------------


@pytest.fixture
def release() -> ReleaseBundle:
    path = get_settings().data_dir / "managed_agents_tests" / f"release-{uuid.uuid4().hex}.tar.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = b"fake release bytes"
    path.write_bytes(data)
    return ReleaseBundle(path=path, version="0.1.0", sha256=hashlib.sha256(data).hexdigest())


async def test_prepare_installs_pinned_release_then_verifies(
    boat: Boat, sleeps: Sleeps, ledger_path: Path, release: ReleaseBundle
) -> None:
    provider, _ = make_provider(boat, sleeps, ledger_path, release=release)
    boat.on("GET", f"/sandboxes/{SID}", info("ready", ttlSeconds=None))
    healthy = envelope({"ready": True, "protocol": 1, "runtime_version": "0.1.0", "engine": "simulated"})
    boat.on("POST", f"/sandboxes/{SID}/commands", finished("", 127), finished("installed\n", 0), finished(healthy))
    await provider.prepare(SID)
    probe, install, verify = boat.calls("POST", f"/sandboxes/{SID}/commands")
    assert json.loads(probe.content)["command"] == json.loads(verify.content)["command"]
    body = json.loads(install.content)
    assert body["user"] == "root"
    assert base64.b64decode(body["stdin"]) == release.path.read_bytes()
    assert release.sha256 in body["command"] and "--version 0.1.0" in body["command"]
    assert body["command"].startswith("sh -c '")

    # Already at the pinned version: a single health probe, nothing installed.
    boat.requests.clear()
    boat.routes[("POST", f"/sandboxes/{SID}/commands")] = [finished(healthy)]
    await provider.prepare(SID)
    assert len(boat.calls("POST", f"/sandboxes/{SID}/commands")) == 1


async def test_prepare_refuses_unsafe_states(
    boat: Boat, sleeps: Sleeps, ledger_path: Path, release: ReleaseBundle
) -> None:
    provider, _ = make_provider(boat, sleeps, ledger_path, release=release)
    boat.on("GET", f"/sandboxes/{SID}", info("ready", ttlSeconds=3600))
    with pytest.raises(ProviderError) as exc:
        await provider.prepare(SID)
    assert exc.value.code == "policy_mismatch"

    boat.routes[("GET", f"/sandboxes/{SID}")] = [info("provisioned")]
    with pytest.raises(ProviderError) as exc:
        await provider.prepare(SID)
    assert exc.value.code == "sandbox_not_ready" and exc.value.retryable

    tampered = ReleaseBundle(path=release.path, version="0.1.0", sha256="0" * 64)
    provider2, _ = make_provider(boat, sleeps, ledger_path, release=tampered)
    boat.routes[("GET", f"/sandboxes/{SID}")] = [info("ready", ttlSeconds=None)]
    boat.on("POST", f"/sandboxes/{SID}/commands", finished("", 127))
    with pytest.raises(ProviderError) as exc:
        await provider2.prepare(SID)
    assert exc.value.code == "invalid_release"


@pytest.mark.parametrize(
    ("version", "bound", "upgrade"), [("0.2.1", True, True), ("0.3.0", True, False), ("0.2.1", False, False)]
)
async def test_model_upgrade_requires_an_older_bound_runtime(
    boat: Boat,
    sleeps: Sleeps,
    ledger_path: Path,
    release: ReleaseBundle,
    monkeypatch: pytest.MonkeyPatch,
    version: str,
    bound: bool,
    upgrade: bool,
) -> None:
    provider, _ = make_provider(boat, sleeps, ledger_path, release=replace(release, version="0.3.0"))
    agent_id = uuid.uuid4()
    health = envelope(
        {
            "ready": True,
            "protocol": 1,
            "runtime_version": version,
            "engine": "pi",
            "agent_id": str(agent_id if bound else uuid.uuid4()),
        }
    )
    boat.on("POST", f"/sandboxes/{SID}/commands", finished(health))
    calls = []

    async def prepare(sandbox_id, *, agent_id):
        calls.append((sandbox_id, agent_id))

    monkeypatch.setattr(provider, "prepare", prepare)
    assert await provider.upgrade_for_model(SID, agent_id) is upgrade
    assert calls == ([(SID, agent_id)] if upgrade else [])


def test_config_validation() -> None:
    with pytest.raises(ValueError):
        BoatConfig(api_key="")
    with pytest.raises(ValueError):
        BoatConfig(api_key=KEY, size="huge")
    with pytest.raises(ValueError):
        BoatConfig(api_key=KEY, agentctl="demarly-agentctl; id")
    assert KEY not in repr(BoatConfig(api_key=KEY))
    cfg = BoatConfig.from_env({"DEMARLY_BOAT_API_KEY": KEY, "DEMARLY_BOAT_SIZE": "default"})
    assert cfg.size == "default" and cfg.base_url == "https://boat.dev/api/v1"


async def test_prepare_stages_a_large_release_in_chunks(boat: Boat, sleeps: Sleeps, ledger_path: Path) -> None:
    data = bytes(range(256)) * (RELEASE_CHUNK_BYTES // 256 + 1)  # just over one chunk
    path = get_settings().data_dir / "managed_agents_tests" / f"release-{uuid.uuid4().hex}.tar.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    big = ReleaseBundle(path=path, version="0.1.0", sha256=hashlib.sha256(data).hexdigest())
    provider, _ = make_provider(boat, sleeps, ledger_path, release=big)
    boat.on("GET", f"/sandboxes/{SID}", info("ready", ttlSeconds=None))
    healthy = envelope({"ready": True, "protocol": 1, "runtime_version": "0.1.0", "engine": "simulated"})
    boat.on(
        "POST", f"/sandboxes/{SID}/commands", finished("", 127), finished(), finished(), finished(), finished(healthy)
    )
    await provider.prepare(SID)
    _, first, second, install, _ = (json.loads(r.content) for r in boat.calls("POST", f"/sandboxes/{SID}/commands"))
    directory = f"/opt/demarly-agent/bootstrap/{big.sha256}"
    assert f"{directory}/0000" in first["command"] and f"{directory}/0001" in second["command"]
    assert base64.b64decode(first["stdin"]) + base64.b64decode(second["stdin"]) == data
    assert first["user"] == "root" and install["stdin"] == "" and f"rm -rf -- {directory}" in install["command"]

    # A chunk that does not land stops before the install, with the release's own error code.
    boat.requests.clear()
    boat.routes[("POST", f"/sandboxes/{SID}/commands")] = [finished("", 127), finished("", 1), finished()]
    with pytest.raises(ProviderError) as failed:
        await provider.prepare(SID)
    assert failed.value.code == "release_upload_failed" and failed.value.retryable
    assert len(boat.calls("POST", f"/sandboxes/{SID}/commands")) == 2
