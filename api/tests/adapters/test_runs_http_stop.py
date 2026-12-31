"""When the direct runs API gets a stop, and what counts as a confirmed one."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest

from demarly.adapters import runs_http
from demarly.adapters.base import StopContext
from tests.adapters import runs_http_fake as fake
from tests.adapters.test_runs_http import _context, adapter, gateway  # noqa: F401 - fixtures

UNKNOWN = "Hermes could not confirm the execution outcome. Resolve the unknown run in Hermes before retrying."
ENDED = [
    ("interrupted", False, "Hermes reported that the run was interrupted. Remote detail."),
    ("unknown", False, UNKNOWN),
    ("execution_unknown", False, UNKNOWN),
    ("timed_out", False, "Hermes reported that the run timed out. Remote detail."),
    ("completed", False, "The run completed, so the stop did not cancel it."),
    ("failed", False, "The run failed, so the stop did not cancel it."),
    ("cancelled", True, "The agent confirmed that the run was cancelled."),
]
UNCERTAIN = ["unknown", "execution_unknown", "timed_out", "interrupted"]
PENDING = "Stop was requested. The agent had not reached cancelled before the wait ended."


@pytest.fixture(autouse=True)
def remote_statuses(monkeypatch):
    monkeypatch.setattr(fake, "TERMINAL", fake.TERMINAL | {"execution_unknown", "timed_out", "interrupted"})


def _run(gateway, status="running"):  # noqa: F811
    run = fake.Run(session_id=None, task="")
    gateway.runs[run.id] = run
    if status != "running":
        run.finish(status, error="Remote detail.")
    return run


def _end_after_next_read(run, status):
    """The next status read still says running. The run has ended by the time a stop arrives."""

    def snapshot():
        del run.snapshot
        before = run.snapshot()
        run.finish(status, error="Remote detail.")
        return before

    run.snapshot = snapshot


async def _stop(adapter, gateway, run, key="test-key"):  # noqa: F811
    return await adapter.stop(
        StopContext(
            tenant_id=uuid4(), handoff={}, agent={}, link=None, config={"base_url": gateway.base_url},
            secrets={"api_key": key}, remote_id=run.id,
        )
    )


@pytest.mark.parametrize(("status", "confirmed", "message"), ENDED)
async def test_an_ended_run_gets_no_stop(gateway, adapter, status, confirmed, message):  # noqa: F811
    result = await _stop(adapter, gateway, _run(gateway, status))
    assert (result.confirmed, result.message) == (confirmed, message)
    assert result.remote_ended and not gateway.stops


@pytest.mark.parametrize(("status", "confirmed", "message"), ENDED)
async def test_a_run_that_ends_before_the_stop_arrives_reports_its_real_outcome(
    gateway, adapter, status, confirmed, message  # noqa: F811
):
    run = _run(gateway)
    _end_after_next_read(run, status)
    result = await _stop(adapter, gateway, run)
    assert (result.confirmed, result.message) == (confirmed, message)
    assert gateway.stops == [run.id]


@pytest.mark.parametrize(("status", "confirmed", "message"), ENDED)
async def test_an_accepted_stop_waits_for_the_final_status(
    gateway, adapter, status, confirmed, message  # noqa: F811
):
    run = _run(gateway)

    async def end():
        await run.stop_requested.wait()
        await asyncio.sleep(0.3)
        run.finish(status, error="Remote detail.")

    ending = asyncio.create_task(end())
    result = await _stop(adapter, gateway, run)
    await ending
    assert (result.confirmed, result.message) == (confirmed, message)
    assert gateway.stops == [run.id]


async def test_a_run_that_keeps_stopping_is_not_confirmed(gateway, adapter, monkeypatch):  # noqa: F811
    monkeypatch.setattr(runs_http, "STOP_WAIT_SECONDS", 0.4)
    run = _run(gateway)
    result = await _stop(adapter, gateway, run)
    assert (result.confirmed, result.message) == (False, PENDING)
    assert not result.remote_ended
    assert run.status == "stopping" and gateway.stops == [run.id]
    assert not (await _stop(adapter, gateway, run)).remote_ended
    assert gateway.stops == [run.id]


async def test_a_stop_refused_for_an_unknown_execution_is_not_confirmed(gateway, adapter):  # noqa: F811
    gateway.stop_refusal = "unknown_execution"
    result = await _stop(adapter, gateway, _run(gateway))
    assert (result.confirmed, result.message) == (False, UNKNOWN)


async def test_a_live_run_gets_the_stop_when_its_status_cannot_be_read(
    gateway, adapter, monkeypatch  # noqa: F811
):
    monkeypatch.setattr(runs_http, "STOP_CHECK_SECONDS", 0.1)
    gateway.status_delay = 0.4
    run = _run(gateway)
    run.stop_requested.set = lambda: run.finish("cancelled")
    result = await _stop(adapter, gateway, run)
    assert result.confirmed is True and gateway.stops == [run.id]


@pytest.mark.parametrize("ending", ["user stop", "timeout", "shutdown"])
@pytest.mark.parametrize("status", [None, *UNCERTAIN])
async def test_dispatch_stops_only_a_live_run(gateway, adapter, monkeypatch, status, ending):  # noqa: F811
    """The run ends just before dispatch does, so no poll or event has reported the outcome yet."""
    monkeypatch.setattr(runs_http, "POLL_SECONDS", 30)
    gateway.events_delay = 2
    ctx, _, _ = _context(gateway.base_url, config={"timeout_seconds": 1 if ending == "timeout" else 20})
    task = None

    async def execute(run):
        await asyncio.sleep(0.4)
        if status:
            run.finish(status, error="Remote detail.")
        if ending == "user stop":
            ctx.cancel.set()
        elif ending == "shutdown":
            task.cancel()
        if not status:
            await run.stop_requested.wait()
            run.finish("cancelled")

    monkeypatch.setattr(fake, "_execute", execute)
    task = asyncio.create_task(adapter.dispatch(ctx))
    if ending == "shutdown":
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        result = await task
        reason = next((message for name, _, message in ENDED if name == status), None)
        if ending == "timeout":
            assert (result.outcome, result.error_code) == ("failed", "timeout")
            assert (reason or "The agent confirmed cancellation.") in result.error
        else:
            assert (result.outcome, result.error) == ("cancelled", reason)
            assert result.error_code == ("stop_unconfirmed" if status else None)
        assert result.retryable is False
    assert gateway.stops == ([] if status else list(gateway.runs)) and len(gateway.creates) == 1


@pytest.mark.parametrize("status", UNCERTAIN)
async def test_shutdown_after_a_reported_outcome_contacts_nothing(
    gateway, adapter, monkeypatch, status  # noqa: F811
):
    async def execute(run):
        run.finish(status)

    monkeypatch.setattr(fake, "_execute", execute)
    gateway.events_delay = 2
    ctx, _, _ = _context(gateway.base_url)
    task = asyncio.create_task(adapter.dispatch(ctx))
    await asyncio.sleep(0.8)  # A poll has seen the outcome. Dispatch still waits for the late event stream.
    reads = gateway.status_reads
    assert reads and not task.done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert gateway.status_reads == reads and not gateway.stops


async def test_dispatch_waits_without_sending_a_second_stop(gateway, adapter, monkeypatch):  # noqa: F811
    ctx, _, _ = _context(gateway.base_url)
    checking = asyncio.Event()

    async def owns_stop():
        checking.set()
        return True

    async def execute(run):
        ctx.cancel.set()
        await checking.wait()
        await asyncio.sleep(0.2)
        run.finish("unknown")

    ctx.stop_in_progress = owns_stop
    monkeypatch.setattr(fake, "_execute", execute)
    async with asyncio.timeout(5):
        result = await adapter.dispatch(ctx)
    assert (result.error_code, result.error, result.remote_ended) == ("stop_unconfirmed", UNKNOWN, True)
    assert len(gateway.creates) == 1 and not gateway.stops
