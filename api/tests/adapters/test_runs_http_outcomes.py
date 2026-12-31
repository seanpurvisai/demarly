"""Uncertain and timed-out Hermes outcomes over the direct runs API."""

from __future__ import annotations

import asyncio

import pytest

from tests.adapters import runs_http_fake as fake
from tests.adapters.test_runs_http import _context, adapter, gateway  # noqa: F401 - fixtures

UNKNOWN = "Hermes could not confirm the execution outcome. Resolve the unknown run in Hermes before retrying."
OUTCOMES = [
    ("interrupted", "Hermes reported that the run was interrupted. Remote detail.", "remote_interrupted"),
    ("unknown", UNKNOWN, "remote_outcome_unknown"),
    ("execution_unknown", UNKNOWN, "remote_outcome_unknown"),
    ("timed_out", "Hermes reported that the run timed out. Remote detail.", "remote_timed_out"),
]


@pytest.fixture(autouse=True)
def remote_statuses(monkeypatch):
    monkeypatch.setattr(fake, "TERMINAL", fake.TERMINAL | {"execution_unknown", "timed_out", "interrupted"})


@pytest.mark.parametrize("source", ["event", "poll"])
@pytest.mark.parametrize(("status", "error", "code"), OUTCOMES)
async def test_uncertain_outcome_ends_without_a_stop_or_retry(
    gateway, adapter, monkeypatch, source, status, error, code  # noqa: F811
):
    async def execute(run):
        await asyncio.sleep(0.1)
        run.finish(status, error="Remote detail.")

    monkeypatch.setattr(fake, "_execute", execute)
    if source == "event":
        gateway.status_delay = 0.6
    else:
        gateway.events_delay = 3
    ctx, _, _ = _context(gateway.base_url, config={"timeout_seconds": 10})
    async with asyncio.timeout(5):
        result = await adapter.dispatch(ctx)
    assert (result.outcome, result.error, result.error_code) == ("failed", error, code)
    assert result.retryable is False and result.remote_id in gateway.runs
    assert len(gateway.creates) == 1 and not gateway.stops


@pytest.mark.parametrize(("status", "error", "code"), OUTCOMES)
async def test_cancel_after_an_uncertain_outcome_does_not_stop_the_run(
    gateway, adapter, monkeypatch, status, error, code  # noqa: F811
):
    ctx, _, _ = _context(gateway.base_url)

    async def execute(run):
        run.finish(status, error="Remote detail.")
        # By now a status poll has seen the outcome, and the adapter waits up to a second for the late stream.
        await asyncio.sleep(0.7)
        ctx.cancel.set()

    monkeypatch.setattr(fake, "_execute", execute)
    gateway.events_delay = 3
    result = await adapter.dispatch(ctx)
    assert (result.outcome, result.error, result.error_code) == ("cancelled", error, "stop_unconfirmed")
    assert result.retryable is False and not gateway.stops


async def test_stop_that_ends_unknown_is_sent_once_and_stays_unconfirmed(
    gateway, adapter, monkeypatch  # noqa: F811
):
    async def execute(run):
        await run.stop_requested.wait()
        run.finish("execution_unknown")

    monkeypatch.setattr(fake, "_execute", execute)
    ctx, _, _ = _context(gateway.base_url)
    asyncio.get_running_loop().call_later(0.2, ctx.cancel.set)
    async with asyncio.timeout(4):  # The final status ends the five-second wait for cancellation.
        result = await adapter.dispatch(ctx)
    assert (result.outcome, result.error, result.error_code) == ("cancelled", UNKNOWN, "stop_unconfirmed")
    assert gateway.stops == [result.remote_id]
