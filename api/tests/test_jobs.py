"""Job queue: claim under concurrency, retry and backoff, dedupe, lost workers, recurring tasks."""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest

from demarly import events, jobs
from demarly.jobs import Job, JobFailed, JobRetry, JobWorker, job_handler, recurring
from demarly.testing import isolated_registries


@pytest.fixture(autouse=True)
def _isolated():
    with isolated_registries():
        yield


async def _status(db, job_id):
    return await db.fetchrow(
        "SELECT status, attempts, last_error, run_at, locked_by, finished_at FROM jobs WHERE id = $1", job_id
    )


async def test_job_errors_redact_credentials_before_logging_and_storage(db, tenant, caplog):
    @job_handler("t.private", max_attempts=1)
    async def handle(job: Job) -> None:
        raise RuntimeError(
            'upstream failed: Authorization: Bearer private-value API_KEY=test-123 password="sensitive words" '
            'https://example.org/api?code=callback-key dmoa_supersecret'
        )

    row = await jobs.enqueue("t.private", {}, tenant_id=tenant)
    await jobs.drain()
    status = await _status(db, row["id"])
    assert status["status"] == "failed" and "upstream failed" in status["last_error"]
    for secret in ("private-value", "test-123", "sensitive words", "callback-key", "supersecret"):
        assert secret not in status["last_error"] + caplog.text


async def test_enqueue_and_drain_runs_the_handler_with_the_job(db, tenant):
    seen: list[Job] = []

    @job_handler("t.simple")
    async def handle(job: Job) -> None:
        seen.append(job)

    row = await jobs.enqueue("t.simple", {"source_id": "abc", "n": 2}, tenant_id=tenant)
    assert (row["status"], row["attempts"], row["kind"], row["max_attempts"]) == ("queued", 0, "t.simple", 5)

    assert await jobs.drain() == 1
    (job,) = seen
    assert (job.id, job.tenant_id, job.kind, job.payload, job.attempts) == (
        row["id"],
        tenant,
        "t.simple",
        {"source_id": "abc", "n": 2},
        1,
    )
    done = await _status(db, row["id"])
    assert done["status"] == "done" and done["finished_at"] is not None and done["locked_by"] is None
    assert await jobs.drain() == 0
    assert (await jobs.get_job(tenant, row["id"]))["status"] == "done"


async def test_enqueue_inside_a_rolled_back_transaction_leaves_no_job(db, tenant):
    @job_handler("t.tx")
    async def handle(job: Job) -> None: ...

    with pytest.raises(RuntimeError):
        async with db.transaction():
            await jobs.enqueue("t.tx", {}, tenant_id=tenant)
            raise RuntimeError("caller failed")
    assert await db.fetchval("SELECT count(*) FROM jobs") == 0


async def test_two_workers_never_run_the_same_job(db, tenant):
    """The core guarantee: concurrent claimers split the queue; nothing runs twice."""
    runs: Counter[str] = Counter()
    active = 0
    peak = 0

    @job_handler("t.concurrent")
    async def handle(job: Job) -> None:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        runs[str(job.id)] += 1
        active -= 1

    total = 60
    ids = [(await jobs.enqueue("t.concurrent", {"i": i}, tenant_id=tenant))["id"] for i in range(total)]

    async def work(worker: JobWorker) -> int:
        count = 0
        while n := await worker.run_once():
            count += n
        return count

    workers = [JobWorker(concurrency=5, worker_id=f"w{i}", run_recurring=False) for i in range(3)]
    counts = await asyncio.gather(*(work(w) for w in workers))

    assert sum(counts) == total
    assert set(runs) == {str(i) for i in ids} and set(runs.values()) == {1}
    assert sum(1 for c in counts if c) >= 2, "expected the work to be shared between workers"
    assert peak > 1
    assert await db.fetchval("SELECT count(*) FROM jobs WHERE status = 'done' AND attempts = 1") == total


async def test_claim_is_atomic_across_simultaneous_claims(db, tenant):
    @job_handler("t.claim")
    async def handle(job: Job) -> None: ...

    for i in range(10):
        await jobs.enqueue("t.claim", {"i": i}, tenant_id=tenant)
    a, b = JobWorker(worker_id="a", run_recurring=False), JobWorker(worker_id="b", run_recurring=False)
    claimed = await asyncio.gather(a.claim(7), b.claim(7), a.claim(7), b.claim(7))
    all_ids = [job.id for batch in claimed for job in batch]
    assert len(all_ids) == 10 and len(set(all_ids)) == 10
    assert await db.fetchval("SELECT count(*) FROM jobs WHERE status = 'running' AND attempts = 1") == 10


async def test_failure_retries_with_backoff_then_succeeds(db, tenant):
    attempts: list[int] = []

    @job_handler("t.flaky", max_attempts=4, backoff=0.05, backoff_max=0.05)
    async def handle(job: Job) -> None:
        attempts.append(job.attempts)
        if job.attempts < 3:
            raise ConnectionError(f"upstream down (attempt {job.attempts})")

    row = await jobs.enqueue("t.flaky", {}, tenant_id=tenant)
    # Inspect a single attempt even if a busy runner takes longer than the 50 ms backoff.
    assert await JobWorker(run_recurring=False).run_once() == 1
    after_first = await _status(db, row["id"])
    assert (after_first["status"], after_first["attempts"]) == ("queued", 1)
    assert "ConnectionError: upstream down (attempt 1)" in after_first["last_error"]
    assert after_first["run_at"] >= row["run_at"] + timedelta(seconds=0.05 * 0.85)

    assert await jobs.drain(wait_scheduled=True, timeout=5) == 2
    assert attempts == [1, 2, 3]
    final = await _status(db, row["id"])
    assert (final["status"], final["attempts"], final["last_error"]) == ("done", 3, None)


async def test_job_fails_permanently_after_max_attempts(db, tenant):
    @job_handler("t.doomed", max_attempts=3, backoff=0.01, backoff_max=0.01)
    async def handle(job: Job) -> None:
        raise ValueError("always broken")

    row = await jobs.enqueue("t.doomed", {}, tenant_id=tenant)
    assert await jobs.drain(wait_scheduled=True, timeout=5) == 3
    final = await _status(db, row["id"])
    assert (final["status"], final["attempts"]) == ("failed", 3)
    assert "always broken" in final["last_error"] and final["finished_at"] is not None
    assert await jobs.drain(wait_scheduled=True) == 0  # a failed job is never picked up again


async def test_backoff_grows_exponentially_and_is_capped():
    spec = jobs.HandlerSpec("k", None, max_attempts=9, timeout=1, backoff=2.0, backoff_max=20.0)  # type: ignore[arg-type]
    for attempt, base in [(1, 2.0), (2, 4.0), (3, 8.0), (4, 16.0), (5, 20.0), (8, 20.0)]:
        assert base * 0.85 <= spec.delay_for(attempt) <= base * 1.15


async def test_job_failed_and_job_retry_and_timeout(db, tenant):
    @job_handler("t.giveup", max_attempts=5)
    async def giveup(job: Job) -> None:
        raise JobFailed("source file is not a PDF")

    @job_handler("t.later", max_attempts=5)
    async def later(job: Job) -> None:
        raise JobRetry("rate limited", delay=120)

    @job_handler("t.slow", max_attempts=1, timeout=0.05)
    async def slow(job: Job) -> None:
        await asyncio.sleep(5)

    a = await jobs.enqueue("t.giveup", {}, tenant_id=tenant)
    b = await jobs.enqueue("t.later", {}, tenant_id=tenant)
    c = await jobs.enqueue("t.slow", {}, tenant_id=tenant)
    assert await jobs.drain() == 3

    gave_up = await _status(db, a["id"])
    assert (gave_up["status"], gave_up["attempts"]) == ("failed", 1) and "not a PDF" in gave_up["last_error"]
    retry = await _status(db, b["id"])
    assert retry["status"] == "queued" and "rate limited" in retry["last_error"]
    assert timedelta(seconds=100) < retry["run_at"] - datetime.now(UTC) < timedelta(seconds=130)
    timed_out = await _status(db, c["id"])
    assert timed_out["status"] == "failed" and "timed out after 0.05s" in timed_out["last_error"]


async def test_dedupe_key_returns_the_live_job(db, tenant, other_tenant):
    ran: list[str] = []

    @job_handler("t.dedupe")
    async def handle(job: Job) -> None:
        ran.append(job.payload["v"])

    first = await jobs.enqueue("t.dedupe", {"v": "one"}, tenant_id=tenant, dedupe_key="src-1")
    again = await jobs.enqueue("t.dedupe", {"v": "two"}, tenant_id=tenant, dedupe_key="src-1")
    assert again["id"] == first["id"] and again["payload"] == {"v": "one"}
    # Different key, different tenant, or no key: separate jobs.
    assert (await jobs.enqueue("t.dedupe", {"v": "k2"}, tenant_id=tenant, dedupe_key="src-2"))["id"] != first["id"]
    assert (await jobs.enqueue("t.dedupe", {"v": "theirs"}, tenant_id=other_tenant, dedupe_key="src-1"))["id"] != first[
        "id"
    ]
    assert (await jobs.enqueue("t.dedupe", {"v": "nokey"}, tenant_id=tenant))["id"] != first["id"]
    concurrent = await asyncio.gather(
        *(jobs.enqueue("t.dedupe", {"v": "race"}, tenant_id=tenant, dedupe_key="race") for _ in range(10))
    )
    assert len({row["id"] for row in concurrent}) == 1

    assert await jobs.drain() == 5
    assert sorted(ran) == ["k2", "nokey", "one", "race", "theirs"]
    # Once the job is finished the key is free again.
    rerun = await jobs.enqueue("t.dedupe", {"v": "after"}, tenant_id=tenant, dedupe_key="src-1")
    assert rerun["id"] != first["id"]


async def test_delay_run_at_and_cancel(db, tenant, other_tenant):
    @job_handler("t.delayed")
    async def handle(job: Job) -> None: ...

    soon = await jobs.enqueue("t.delayed", {}, tenant_id=tenant, delay=3600)
    at = await jobs.enqueue("t.delayed", {}, tenant_id=tenant, run_at=datetime.now(UTC) + timedelta(hours=2))
    assert await jobs.drain() == 0
    assert timedelta(minutes=59) < soon["run_at"] - datetime.now(UTC) < timedelta(minutes=61)

    assert await jobs.get_job(other_tenant, soon["id"]) is None
    assert await jobs.cancel_job(other_tenant, soon["id"]) is False  # not theirs
    assert await jobs.cancel_job(tenant, soon["id"]) is True
    assert await jobs.cancel_job(tenant, soon["id"]) is False
    assert (await _status(db, soon["id"]))["status"] == "cancelled"
    assert (await _status(db, at["id"]))["status"] == "queued"


async def test_jobs_without_a_registered_handler_are_left_alone(db, tenant):
    @job_handler("t.known")
    async def handle(job: Job) -> None: ...

    unknown = await jobs.enqueue("t.unknown_kind", {}, tenant_id=tenant)
    await jobs.enqueue("t.known", {}, tenant_id=tenant)
    assert await jobs.drain() == 1
    assert (await _status(db, unknown["id"]))["status"] == "queued"


async def test_lost_worker_job_is_requeued_then_failed_when_out_of_attempts(db, tenant):
    @job_handler("t.lost", max_attempts=2)
    async def handle(job: Job) -> None: ...

    row = await jobs.enqueue("t.lost", {}, tenant_id=tenant)
    dead = JobWorker(worker_id="dead", lock_timeout=30, run_recurring=False)
    assert len(await dead.claim(1)) == 1  # claimed, then the process "dies"

    survivor = JobWorker(worker_id="survivor", lock_timeout=30, run_recurring=False)
    assert await survivor.reap_lost() == 0  # heartbeat is fresh: not lost yet
    await db.execute("UPDATE jobs SET locked_at = now() - interval '31 seconds' WHERE id = $1", row["id"])
    assert await survivor.reap_lost() == 1
    requeued = await _status(db, row["id"])
    assert (requeued["status"], requeued["attempts"], requeued["locked_by"]) == ("queued", 1, None)
    assert "worker lost" in requeued["last_error"]

    # The dead worker's late completion must not win: its compare-and-set no longer matches.
    await dead._execute(Job.from_row({**row, "attempts": 1}))
    assert (await _status(db, row["id"]))["status"] == "queued"

    assert len(await dead.claim(1)) == 1  # second (last) attempt is also lost
    await db.execute("UPDATE jobs SET locked_at = now() - interval '31 seconds' WHERE id = $1", row["id"])
    assert await survivor.reap_lost() == 1
    assert (await _status(db, row["id"]))["status"] == "failed"


async def test_heartbeat_keeps_a_long_job_from_being_reaped(db, tenant):
    release = asyncio.Event()

    @job_handler("t.long")
    async def handle(job: Job) -> None:
        await release.wait()

    row = await jobs.enqueue("t.long", {}, tenant_id=tenant)
    worker = JobWorker(concurrency=1, poll_interval=0.02, lock_timeout=0.4, run_recurring=False)
    await worker.start()
    try:
        await asyncio.sleep(1.0)  # well past the lock timeout; maintenance heartbeats every 0.1s
        assert (await _status(db, row["id"]))["status"] == "running"
        assert (await _status(db, row["id"]))["attempts"] == 1
        release.set()
        async with asyncio.timeout(5):
            while (await _status(db, row["id"]))["status"] != "done":
                await asyncio.sleep(0.02)
    finally:
        release.set()
        await worker.stop()


async def test_worker_loop_wakes_on_notify_and_respects_concurrency(db, tenant, event_hub):
    active = 0
    peak = 0
    done = asyncio.Event()
    finished = 0

    @job_handler("t.loop")
    async def handle(job: Job) -> None:
        nonlocal active, peak, finished
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.05)
        active -= 1
        finished += 1
        if finished == 6:
            done.set()

    # A long poll interval proves the wake-up comes from NOTIFY, not from polling.
    worker = JobWorker(concurrency=2, poll_interval=30, run_recurring=False)
    await worker.start()
    try:
        await asyncio.sleep(0.1)
        for i in range(6):
            await jobs.enqueue("t.loop", {"i": i}, tenant_id=tenant)
        async with asyncio.timeout(5):
            await done.wait()
        assert peak == 2
    finally:
        await worker.stop()
    assert await db.fetchval("SELECT count(*) FROM jobs WHERE status = 'done'") == 6


async def test_stop_releases_a_running_job_without_spending_an_attempt(db, tenant):
    started = asyncio.Event()

    @job_handler("t.shutdown")
    async def handle(job: Job) -> None:
        started.set()
        await asyncio.sleep(60)

    row = await jobs.enqueue("t.shutdown", {}, tenant_id=tenant)
    worker = JobWorker(concurrency=1, poll_interval=0.02, run_recurring=False)
    await worker.start()
    async with asyncio.timeout(5):
        await started.wait()
    await worker.stop(timeout=0.05)
    released = await _status(db, row["id"])
    assert (released["status"], released["attempts"], released["locked_by"]) == ("queued", 0, None)


async def test_duplicate_handler_registration_raises():
    @job_handler("t.dup")
    async def one(job: Job) -> None: ...

    with pytest.raises(ValueError, match="already has a handler"):

        @job_handler("t.dup")
        async def two(job: Job) -> None: ...

    with pytest.raises(ValueError):
        job_handler("t.bad", max_attempts=0)(one)


async def test_recurring_runs_once_per_interval_across_processes(db):
    calls = 0

    @recurring("t.sweep", every=30)
    async def sweep() -> None:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.02)

    # Eight "processes" tick at the same moment: exactly one wins the compare-and-set.
    results = await asyncio.gather(*(jobs.run_recurring("t.sweep") for _ in range(8)))
    assert sorted(results) == [False] * 7 + [True] and calls == 1
    assert await jobs.run_recurring("t.sweep") is False  # still inside the interval

    await db.execute("UPDATE recurring_tasks SET last_run_at = now() - interval '31 seconds' WHERE name = 't.sweep'")
    assert await jobs.run_recurring("t.sweep") is True and calls == 2
    assert await jobs.run_recurring("t.sweep", force=True) is True and calls == 3
    row = await db.fetchrow("SELECT last_status, last_error, run_count FROM recurring_tasks WHERE name = 't.sweep'")
    assert (row["last_status"], row["last_error"], row["run_count"]) == ("ok", None, 3)


async def test_recurring_error_is_recorded_not_raised(db):
    @recurring("t.broken", every=10)
    async def broken() -> None:
        raise RuntimeError("sweep exploded")

    assert await jobs.run_recurring("t.broken") is True
    row = await db.fetchrow("SELECT last_status, last_error FROM recurring_tasks WHERE name = 't.broken'")
    assert row["last_status"] == "error" and "sweep exploded" in row["last_error"]


async def test_worker_runs_recurring_tasks(db):
    ticks = 0
    ticked = asyncio.Event()

    @recurring("t.fast", every=0.2)
    async def fast() -> None:
        nonlocal ticks
        ticks += 1
        if ticks >= 2:
            ticked.set()

    worker = JobWorker(poll_interval=0.05)
    await worker.start()
    try:
        async with asyncio.timeout(6):
            await ticked.wait()
    finally:
        await worker.stop()
    assert ticks >= 2


async def test_core_recurring_tasks_are_registered_and_run(db, tenant):
    registered = jobs.registered_recurring()
    assert {"jobs.prune", "events.sweep_outbox"} <= set(registered)

    @job_handler("t.old")
    async def handle(job: Job) -> None: ...

    old = await jobs.enqueue("t.old", {}, tenant_id=tenant)
    fresh = await jobs.enqueue("t.old", {}, tenant_id=tenant)
    await jobs.drain()
    await db.execute("UPDATE jobs SET finished_at = now() - interval '8 days' WHERE id = $1", old["id"])
    await db.execute(
        "INSERT INTO event_outbox (tenant_id, topic, payload, created_at) "
        "VALUES ($1, 'tenant', '{}', now() - interval '2 hours')",
        tenant,
    )
    assert await jobs.run_recurring("jobs.prune", force=True) is True
    assert await jobs.run_recurring("events.sweep_outbox", force=True) is True
    assert await jobs.get_job(tenant, old["id"]) is None
    assert await jobs.get_job(tenant, fresh["id"]) is not None
    assert await db.fetchval("SELECT count(*) FROM event_outbox") == 0
    assert events.sweep_outbox is registered["events.sweep_outbox"].func
