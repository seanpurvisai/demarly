"""The managed-agent provider contract and the durable fake (no database needed)."""

from __future__ import annotations

import subprocess
import sys
import textwrap
import uuid
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from demarly.config import get_settings
from demarly.features.managed_agents import provider as provider_mod
from demarly.features.managed_agents.provider import (
    FakeProvider,
    ManagedProvider,
    ProviderError,
    get_provider,
    sanitize_detail,
    simulated_reply,
)

API_DIR = Path(__file__).resolve().parents[2]
START = {"run_id": "run-1", "session_id": "sess-1", "model_id": "grok-4", "input": "Say hello to the team"}


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def state_path() -> Path:
    # Inside the suite's own throwaway data dir (removed by tests/conftest.py at session end).
    return get_settings().data_dir / "managed_agents_tests" / f"{uuid.uuid4().hex}.sqlite3"


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def fake(state_path: Path, clock: Clock) -> FakeProvider:
    return FakeProvider(state_path, step_seconds=1.0, provision_polls=1, clock=clock)


async def ready_sandbox(fake: FakeProvider, agent: UUID | None = None) -> str:
    sandbox = await fake.create(request_key=f"key-{uuid4()}", agent_id=agent or uuid4())
    assert await fake.status(sandbox) == "provisioning"
    assert await fake.status(sandbox) == "ready"
    await fake.prepare(sandbox)
    return sandbox


def test_get_provider_reads_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(provider_mod.PROVIDER_ENV, raising=False)
    assert get_provider() is None
    for value in ("boat", "Fake2", "", "none"):
        monkeypatch.setenv(provider_mod.PROVIDER_ENV, value)
        assert get_provider() is None
    monkeypatch.setenv(provider_mod.PROVIDER_ENV, "fake")
    chosen = get_provider()
    assert isinstance(chosen, FakeProvider)
    assert isinstance(chosen, ManagedProvider)
    assert chosen.path == get_settings().data_dir / "managed_agents" / "fake_provider.sqlite3"


def test_provider_error_is_sanitized() -> None:
    err = ProviderError("auth_failed", "got Bearer abcdef123456 and sk-live_0123456789abcdef\nsecond line")
    assert err.code == "auth_failed"
    assert err.retryable is False
    assert "abcdef123456" not in err.detail and "0123456789abcdef" not in err.detail
    assert "\n" not in err.detail
    assert len(sanitize_detail("x" * 1000)) <= 300


async def test_create_is_idempotent_by_request_key(fake: FakeProvider) -> None:
    agent = uuid4()
    first = await fake.create(request_key="op-1", agent_id=agent)
    assert await fake.create(request_key="op-1", agent_id=agent) == first
    assert await fake.create(request_key="op-2", agent_id=agent) != first
    with pytest.raises(ProviderError) as exc:
        await fake.create(request_key="op-1", agent_id=uuid4())
    assert exc.value.code == "idempotency_conflict" and not exc.value.retryable


async def test_lifecycle_states(fake: FakeProvider) -> None:
    sandbox = await fake.create(request_key="k", agent_id=uuid4())
    with pytest.raises(ProviderError) as exc:
        await fake.prepare(sandbox)
    assert exc.value.code == "sandbox_not_ready" and exc.value.retryable
    assert await fake.status(sandbox) == "provisioning"
    assert await fake.status(sandbox) == "ready"
    with pytest.raises(ProviderError) as exc:
        await fake.command(sandbox, "health", {})
    assert exc.value.code == "runtime_not_installed"
    await fake.prepare(sandbox)
    await fake.prepare(sandbox)  # idempotent
    assert (await fake.command(sandbox, "health", {}))["ready"] is True

    await fake.stop(sandbox)
    await fake.stop(sandbox)
    assert await fake.status(sandbox) == "stopped"
    with pytest.raises(ProviderError) as exc:
        await fake.command(sandbox, "health", {})
    assert exc.value.code == "sandbox_stopped"
    await fake.start(sandbox)
    await fake.start(sandbox)
    assert await fake.status(sandbox) == "ready"
    assert (await fake.command(sandbox, "health", {}))["ready"] is True  # prepared state survives stop

    await fake.delete(sandbox)
    await fake.delete(sandbox)
    assert await fake.status(sandbox) == "deleting"
    assert await fake.status(sandbox) == "missing"
    await fake.delete(sandbox)
    assert await fake.status(sandbox) == "missing"
    assert await fake.status("fake-never-existed") == "missing"
    for call in (fake.prepare, fake.start, fake.stop):
        with pytest.raises(ProviderError) as exc:
            await call(sandbox)
        assert exc.value.code == "sandbox_missing"


async def test_run_events_follow_the_clock(fake: FakeProvider, clock: Clock) -> None:
    sandbox = await ready_sandbox(fake)
    assert await fake.command(sandbox, "start_run", START) == {"run_id": "run-1", "session_id": "sess-1"}
    page = await fake.command(sandbox, "read_run_events", {"run_id": "run-1", "after_seq": 0})
    assert page == {"found": True, "events": [], "state": "running"}

    clock.now += 2
    page = await fake.command(sandbox, "read_run_events", {"run_id": "run-1", "after_seq": 0})
    assert [e["seq"] for e in page["events"]] == [1, 2] and page["state"] == "running"
    clock.now += 10
    page = await fake.command(sandbox, "read_run_events", {"run_id": "run-1", "after_seq": 2})
    assert [(e["seq"], e["kind"]) for e in page["events"]] == [(3, "assistant"), (4, "result")]
    assert page["state"] == "done"
    chunks = simulated_reply("grok-4", START["input"])
    assert page["events"][-1]["text"] == "".join(chunks)
    assert chunks[0].startswith("[simulated grok-4]")

    other = await fake.command(sandbox, "start_run", {**START, "run_id": "run-2", "model_id": "claude-sonnet"})
    assert other["run_id"] == "run-2"
    clock.now += 10
    page2 = await fake.command(sandbox, "read_run_events", {"run_id": "run-2", "after_seq": 0})
    assert page2["events"][-1]["text"] != page["events"][-1]["text"]  # model-dependent
    assert "[simulated claude-sonnet]" in page2["events"][-1]["text"]

    missing = await fake.command(sandbox, "read_run_events", {"run_id": "nope", "after_seq": 0})
    assert missing == {"found": False, "events": [], "state": "unknown"}


async def test_start_run_replay_and_conflict(fake: FakeProvider) -> None:
    sandbox = await ready_sandbox(fake)
    await fake.command(sandbox, "start_run", START)
    assert await fake.command(sandbox, "start_run", dict(START)) == {"run_id": "run-1", "session_id": "sess-1"}
    for change in ({"input": "different"}, {"model_id": "other"}, {"session_id": "sess-2"}):
        with pytest.raises(ProviderError) as exc:
            await fake.command(sandbox, "start_run", {**START, **change})
        assert exc.value.code == "run_conflict" and not exc.value.retryable


@pytest.mark.parametrize(
    ("operation", "payload", "code"),
    [
        ("rm", {}, "unsupported_operation"),
        ("start_run", {**START, "run_id": "../etc"}, "invalid_payload"),
        ("start_run", {**START, "input": 5}, "invalid_payload"),
        ("start_run", {**START, "input": "x" * 70_000}, "invalid_payload"),
        ("start_run", {**START, "model_id": ""}, "invalid_payload"),
        ("read_run_events", {"run_id": "r", "after_seq": -1}, "invalid_payload"),
        ("read_run_events", {"run_id": "r", "after_seq": True}, "invalid_payload"),
        ("cancel_run", {}, "invalid_payload"),
    ],
)
async def test_command_validation(fake: FakeProvider, operation: str, payload: dict, code: str) -> None:
    sandbox = await ready_sandbox(fake)
    with pytest.raises(ProviderError) as exc:
        await fake.command(sandbox, operation, payload)
    assert exc.value.code == code


async def test_cancel(fake: FakeProvider, clock: Clock) -> None:
    sandbox = await ready_sandbox(fake)
    await fake.command(sandbox, "start_run", START)
    clock.now += 1.5
    assert await fake.command(sandbox, "cancel_run", {"run_id": "run-1"}) == {"confirmed": True}
    assert await fake.command(sandbox, "cancel_run", {"run_id": "run-1"}) == {"confirmed": True}
    clock.now += 100
    page = await fake.command(sandbox, "read_run_events", {"run_id": "run-1", "after_seq": 0})
    assert [e["kind"] for e in page["events"]] == ["assistant", "cancelled"]
    assert page["state"] == "cancelled"

    await fake.command(sandbox, "start_run", {**START, "run_id": "run-2"})
    clock.now += 100
    assert await fake.command(sandbox, "cancel_run", {"run_id": "run-2"}) == {"confirmed": False}

    # Cancel before start (lost start acknowledgement): a late start never runs.
    assert await fake.command(sandbox, "cancel_run", {"run_id": "run-3"}) == {"confirmed": True}
    await fake.command(sandbox, "start_run", {**START, "run_id": "run-3"})
    clock.now += 100
    page = await fake.command(sandbox, "read_run_events", {"run_id": "run-3", "after_seq": 0})
    assert page["state"] == "cancelled" and [e["kind"] for e in page["events"]] == ["cancelled"]


async def test_failure_and_drain(fake: FakeProvider, clock: Clock) -> None:
    sandbox = await ready_sandbox(fake)
    await fake.command(sandbox, "start_run", {**START, "input": "please [fake:fail]"})
    clock.now += 100
    page = await fake.command(sandbox, "read_run_events", {"run_id": "run-1", "after_seq": 0})
    assert page["state"] == "failed" and [e["kind"] for e in page["events"]] == ["assistant", "failed"]

    await fake.command(sandbox, "start_run", {**START, "run_id": "run-2"})
    assert await fake.command(sandbox, "drain", {}) == {"draining": True, "active_runs": 1}
    assert (await fake.command(sandbox, "health", {}))["ready"] is False
    with pytest.raises(ProviderError) as exc:
        await fake.command(sandbox, "start_run", {**START, "run_id": "run-3"})
    assert exc.value.code == "runtime_draining"
    await fake.stop(sandbox)
    await fake.start(sandbox)
    assert (await fake.command(sandbox, "health", {}))["ready"] is True


async def test_runs_are_scoped_to_their_sandbox(fake: FakeProvider) -> None:
    mine = await ready_sandbox(fake)
    theirs = await ready_sandbox(fake)
    await fake.command(mine, "start_run", START)
    page = await fake.command(theirs, "read_run_events", {"run_id": "run-1", "after_seq": 0})
    assert page["found"] is False
    assert await fake.command(theirs, "cancel_run", {"run_id": "run-1"}) == {"confirmed": True}
    mine_page = await fake.command(mine, "read_run_events", {"run_id": "run-1", "after_seq": 0})
    assert mine_page["state"] == "running"


async def test_simulated_provider_rolls_back_a_failed_transaction(fake: FakeProvider) -> None:
    sandbox = await ready_sandbox(fake)

    def interrupted(conn):
        conn.execute("DELETE FROM sandboxes WHERE sandbox_id = ?", (sandbox,))
        raise RuntimeError("interrupted")

    with pytest.raises(RuntimeError, match="interrupted"):
        await fake._run(interrupted)
    assert await fake.status(sandbox) == "ready"


async def test_state_survives_a_restart_and_runs_finish_while_away(state_path: Path, clock: Clock) -> None:
    first = FakeProvider(state_path, step_seconds=1.0, clock=clock)
    agent = uuid4()
    sandbox = await first.create(request_key="op", agent_id=agent)
    await first.status(sandbox)
    await first.prepare(sandbox)
    await first.command(sandbox, "start_run", START)
    del first  # the API process goes away mid-run

    clock.now += 60
    second = FakeProvider(state_path, step_seconds=1.0, clock=clock)
    assert await second.create(request_key="op", agent_id=agent) == sandbox
    assert await second.status(sandbox) == "ready"
    page = await second.command(sandbox, "read_run_events", {"run_id": "run-1", "after_seq": 0})
    assert page["state"] == "done" and len(page["events"]) == 4
    assert await second.command(sandbox, "start_run", START) == {"run_id": "run-1", "session_id": "sess-1"}


def test_independent_processes_share_the_fake(state_path: Path) -> None:
    """A second OS process reattaches to sandboxes and runs the first one created."""
    agent = str(uuid4())
    script = textwrap.dedent(
        """
        import asyncio, json, sys
        from uuid import UUID
        from demarly.features.managed_agents.provider import FakeProvider

        async def main(path, agent, step):
            fake = FakeProvider(path, step_seconds=float(step), provision_polls=1)
            sandbox = await fake.create(request_key="shared", agent_id=UUID(agent))
            await fake.status(sandbox)
            await fake.prepare(sandbox)
            run = {"run_id": "r1", "session_id": "s1", "model_id": "grok-4", "input": "hi"}
            started = await fake.command(sandbox, "start_run", run)
            page = await fake.command(sandbox, "read_run_events", {"run_id": "r1", "after_seq": 0})
            print(json.dumps({"sandbox": sandbox, "started": started, "state": page["state"]}))

        asyncio.run(main(*sys.argv[1:]))
        """
    )

    def run(step: str) -> dict:
        out = subprocess.run(
            [sys.executable, "-c", script, str(state_path), agent, step],
            cwd=API_DIR,
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        import json

        return json.loads(out.stdout.strip().splitlines()[-1])

    first = run("0")
    second = run("0")
    assert first["sandbox"] == second["sandbox"]
    assert first["started"] == second["started"] == {"run_id": "r1", "session_id": "s1"}
    assert second["state"] == "done"
