"""Durable job queue and recurring tasks, in Postgres, run by the API process.

    @job_handler("kb.ingest", max_attempts=5, timeout=300)
    async def ingest(job: Job) -> None:
        source_id = job.payload["source_id"]          # job.tenant_id, job.attempts, job.id

    await enqueue("kb.ingest", {"source_id": str(source_id)}, tenant_id=tenant_id, dedupe_key=str(source_id))

    @recurring("handoffs.sweep", every=30)
    async def sweep() -> None: ...

Guarantees

* A job is a row. `enqueue` inside `db.transaction()` commits or rolls back with the caller's work.
* Claiming is one statement with `FOR UPDATE SKIP LOCKED`, so several workers (and several API
  processes) never run the same job at the same time.
* A raised exception retries the job with exponential backoff until `max_attempts`, then marks it
  `failed`. Raise `JobFailed` to give up at once, `JobRetry(delay=...)` to choose the delay.
* A running job is heartbeated. If its process dies, another worker requeues it after
  `JOBS_LOCK_TIMEOUT` seconds. Handlers must therefore be safe to run more than once.
* `dedupe_key`: at most one queued or running job per (tenant, kind, key); a second `enqueue`
  returns the existing job.
* A recurring task runs in one process per interval (compare-and-set on `recurring_tasks`), at
  roughly `every` seconds. It takes no arguments and should sweep across tenants itself.

In tests the worker loop is off; call `await drain()` to run what is due, or call a handler directly.
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import re
import secrets as _stdlib_secrets
import socket
import time
import traceback
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from demarly import db
from demarly.config import get_settings

logger = logging.getLogger("demarly.jobs")

WAKE_CHANNEL = "demarly_jobs"
DEFAULT_MAX_ATTEMPTS = 5

JobFunc = Callable[["Job"], Awaitable[Any]]
RecurringFunc = Callable[[], Awaitable[Any]]


@dataclass(frozen=True)
class Job:
    id: UUID
    tenant_id: UUID
    kind: str
    payload: dict[str, Any]
    attempts: int  # 1 on the first run
    max_attempts: int
    run_at: datetime
    created_at: datetime
    dedupe_key: str | None = None

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> Job:
        return cls(
            id=row["id"],
            tenant_id=row["tenant_id"],
            kind=row["kind"],
            payload=row["payload"] or {},
            attempts=row["attempts"],
            max_attempts=row["max_attempts"],
            run_at=row["run_at"],
            created_at=row["created_at"],
            dedupe_key=row["dedupe_key"],
        )


class JobRetry(Exception):
    """Raise from a handler to retry later. `delay` (seconds) overrides the backoff."""

    def __init__(self, message: str = "retry requested", *, delay: float | None = None) -> None:
        super().__init__(message)
        self.delay = delay


class JobFailed(Exception):
    """Raise from a handler to fail the job now, without further attempts."""


@dataclass(frozen=True)
class HandlerSpec:
    kind: str
    func: JobFunc
    max_attempts: int
    timeout: float
    backoff: float
    backoff_max: float

    def delay_for(self, attempts: int) -> float:
        base = min(self.backoff * (2 ** max(attempts - 1, 0)), self.backoff_max)
        return base * random.uniform(0.85, 1.15)


@dataclass(frozen=True)
class RecurringSpec:
    name: str
    func: RecurringFunc
    every: float
    timeout: float


_HANDLERS: dict[str, HandlerSpec] = {}
_RECURRING: dict[str, RecurringSpec] = {}


def _same_function(a: Callable[..., Any], b: Callable[..., Any]) -> bool:
    return (a.__module__, a.__qualname__) == (b.__module__, b.__qualname__)


def job_handler(
    kind: str,
    *,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    timeout: float = 300.0,
    backoff: float = 5.0,
    backoff_max: float = 600.0,
) -> Callable[[JobFunc], JobFunc]:
    """Register the handler for a job kind. One handler per kind; a duplicate raises."""

    def decorate(func: JobFunc) -> JobFunc:
        existing = _HANDLERS.get(kind)
        if existing is not None and not _same_function(existing.func, func):
            raise ValueError(
                f"job kind {kind!r} already has a handler: {existing.func.__module__}.{existing.func.__qualname__}"
            )
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        _HANDLERS[kind] = HandlerSpec(kind, func, max_attempts, timeout, backoff, backoff_max)
        return func

    return decorate


def recurring(name: str, *, every: float, timeout: float = 300.0) -> Callable[[RecurringFunc], RecurringFunc]:
    """Register a periodic task that runs about every `every` seconds in one API process."""

    def decorate(func: RecurringFunc) -> RecurringFunc:
        existing = _RECURRING.get(name)
        if existing is not None and not _same_function(existing.func, func):
            raise ValueError(f"recurring task {name!r} is already registered")
        if every <= 0:
            raise ValueError("every must be positive")
        _RECURRING[name] = RecurringSpec(name, func, float(every), timeout)
        return func

    return decorate


def registered_handlers() -> dict[str, HandlerSpec]:
    return dict(_HANDLERS)


def registered_recurring() -> dict[str, RecurringSpec]:
    return dict(_RECURRING)


# --------------------------------------------------------------------------------------------
# Enqueue and inspect
# --------------------------------------------------------------------------------------------


async def enqueue(
    kind: str,
    payload: dict[str, Any] | None = None,
    *,
    tenant_id: UUID,
    delay: float | None = None,
    run_at: datetime | None = None,
    dedupe_key: str | None = None,
    max_attempts: int | None = None,
) -> dict[str, Any]:
    """Queue a job and return its row. With `dedupe_key`, returns the live job that already holds the key."""
    if max_attempts is None:
        spec = _HANDLERS.get(kind)
        max_attempts = spec.max_attempts if spec else DEFAULT_MAX_ATTEMPTS
    insert = """
        INSERT INTO jobs (tenant_id, kind, payload, run_at, dedupe_key, max_attempts)
        VALUES ($1, $2, $3, coalesce($4, now() + make_interval(secs => $5)), $6, $7)
        ON CONFLICT (tenant_id, kind, dedupe_key)
            WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'running')
            DO NOTHING
        RETURNING *
    """
    args = (tenant_id, kind, payload or {}, run_at, float(delay or 0.0), dedupe_key, max_attempts)
    for _ in range(3):
        row = await db.fetchrow(insert, *args)
        if row is not None:
            if run_at is None and not delay:
                await db.execute("SELECT pg_notify($1, $2)", WAKE_CHANNEL, kind)
            return row
        existing = await db.fetchrow(
            """
            SELECT * FROM jobs
            WHERE tenant_id = $1 AND kind = $2 AND dedupe_key = $3 AND status IN ('queued', 'running')
            """,
            tenant_id,
            kind,
            dedupe_key,
        )
        if existing is not None:
            return existing
        # The job holding the key finished between the two statements; insert again.
    raise RuntimeError(f"could not enqueue {kind!r} with dedupe key {dedupe_key!r}")


async def get_job(tenant_id: UUID, job_id: UUID) -> dict[str, Any] | None:
    return await db.fetchrow("SELECT * FROM jobs WHERE tenant_id = $1 AND id = $2", tenant_id, job_id)


async def cancel_job(tenant_id: UUID, job_id: UUID) -> bool:
    """Cancel a job that has not started. Returns False when it is running or already finished."""
    return (
        await db.execute_count(
            """
            UPDATE jobs SET status = 'cancelled', finished_at = now()
            WHERE tenant_id = $1 AND id = $2 AND status = 'queued'
            """,
            tenant_id,
            job_id,
        )
        > 0
    )


# --------------------------------------------------------------------------------------------
# Worker
# --------------------------------------------------------------------------------------------


_CREDENTIAL = re.compile(
    r"(?i)\b(?:bearer|basic)\s+\S+|(?:https?|postgres(?:ql)?)://[^\s]+"
    r"|\b(?:dml|dmoa|dmor|dmoc|dbr|dvs|dmcs)_[\w-]+|\bsk-[\w-]+"
    r"""|\b[\w-]{0,64}(?:api[_-]?key|token|password|secret|authorization)["']?\s*[:=]\s*"""
    r"""(?:"[^"]*"|'[^']*'|(?:bearer\s+|basic\s+)?[^\s,;]+)"""
)


def _short_error(exc: BaseException) -> str:
    text = "".join(traceback.format_exception_only(type(exc), exc)).strip()
    return _CREDENTIAL.sub("[redacted]", text)[:2000]


class JobWorker:
    def __init__(
        self,
        *,
        concurrency: int | None = None,
        poll_interval: float | None = None,
        lock_timeout: float | None = None,
        worker_id: str | None = None,
        run_recurring: bool = True,
    ) -> None:
        settings = get_settings()
        self.concurrency = concurrency or settings.jobs_concurrency
        self.poll_interval = poll_interval or settings.jobs_poll_interval
        self.lock_timeout = lock_timeout or settings.jobs_lock_timeout
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{_stdlib_secrets.token_hex(3)}"
        self.run_recurring = run_recurring
        self._running: dict[UUID, asyncio.Task[None]] = {}
        self._loops: list[asyncio.Task[None]] = []
        self._wake = asyncio.Event()
        self._stopping = False
        self._unsubscribe: Callable[[], None] | None = None

    # -- lifecycle --

    async def start(self) -> None:
        if self._loops:
            return
        self._stopping = False
        from demarly import events  # late import: events registers a recurring task with this module

        if events.hub_running():
            self._unsubscribe = await events.get_hub().on_channel(WAKE_CHANNEL, lambda _payload: self.wake())
        self._loops = [
            asyncio.create_task(self._claim_loop(), name="demarly-jobs-claim"),
            asyncio.create_task(self._maintenance_loop(), name="demarly-jobs-maintenance"),
        ]
        if self.run_recurring:
            self._loops.append(asyncio.create_task(self._recurring_loop(), name="demarly-jobs-recurring"))

    async def stop(self, *, timeout: float = 10.0) -> None:
        """Stop claiming, give running jobs `timeout` seconds, then release the rest back to the queue."""
        self._stopping = True
        self._wake.set()
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        for task in self._loops:
            task.cancel()
        await asyncio.gather(*self._loops, return_exceptions=True)
        self._loops = []
        running = list(self._running.values())
        if running:
            _done, pending = await asyncio.wait(running, timeout=timeout)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
        self._running.clear()

    def wake(self) -> None:
        self._wake.set()

    # -- claiming --

    async def claim(self, limit: int) -> list[Job]:
        """Atomically take up to `limit` due jobs this process has handlers for."""
        kinds = list(_HANDLERS)
        if limit <= 0 or not kinds:
            return []
        rows = await db.fetch(
            """
            WITH next AS (
                SELECT id FROM jobs
                WHERE status = 'queued' AND run_at <= now() AND kind = ANY($1::text[])
                ORDER BY run_at, created_at
                LIMIT $2
                FOR UPDATE SKIP LOCKED
            )
            UPDATE jobs j
            SET status = 'running', locked_at = now(), locked_by = $3, attempts = j.attempts + 1
            FROM next WHERE j.id = next.id
            RETURNING j.*
            """,
            kinds,
            limit,
            self.worker_id,
        )
        rows.sort(key=lambda r: (r["run_at"], r["created_at"]))
        return [Job.from_row(r) for r in rows]

    async def run_once(self) -> int:
        """Claim what is due (up to the concurrency limit), run it to completion, return the count."""
        jobs = await self.claim(self.concurrency)
        if jobs:
            await asyncio.gather(*(self._execute(job) for job in jobs))
        return len(jobs)

    async def _claim_loop(self) -> None:
        while not self._stopping:
            try:
                free = self.concurrency - len(self._running)
                claimed = await self.claim(free) if free > 0 else []
                for job in claimed:
                    task = asyncio.create_task(self._execute(job), name=f"demarly-job-{job.kind}")
                    self._running[job.id] = task
                    task.add_done_callback(lambda _t, job_id=job.id: self._finished(job_id))
                if claimed and len(claimed) == free:
                    continue  # the queue may hold more; do not wait
                self._wake.clear()
                try:
                    async with asyncio.timeout(self.poll_interval):
                        await self._wake.wait()
                except TimeoutError:
                    pass
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("job claim loop error; retrying")
                await asyncio.sleep(min(self.poll_interval * 2, 5.0))

    def _finished(self, job_id: UUID) -> None:
        self._running.pop(job_id, None)
        self._wake.set()  # a slot is free

    # -- running one job --

    async def _execute(self, job: Job) -> None:
        spec = _HANDLERS.get(job.kind)
        if spec is None:  # claim() filters by registered kinds, so this means a handler was removed
            await self._retry_or_fail(job, None, f"no handler registered for kind {job.kind!r}", delay=30.0)
            return
        try:
            async with asyncio.timeout(spec.timeout):
                await spec.func(job)
        except asyncio.CancelledError:
            # Shutdown: hand the job back without counting the attempt.
            await asyncio.shield(self._release(job))
            raise
        except JobFailed as exc:
            await self._mark_failed(job, _short_error(exc))
        except JobRetry as exc:
            await self._retry_or_fail(job, spec, _short_error(exc), delay=exc.delay)
        except TimeoutError as exc:
            message = _short_error(exc) if str(exc) else f"timed out after {spec.timeout:g}s"
            await self._retry_or_fail(job, spec, message)
        except Exception as exc:
            logger.warning("job %s (%s) attempt %d failed: %s", job.id, job.kind, job.attempts, _short_error(exc))
            await self._retry_or_fail(job, spec, _short_error(exc))
        else:
            await db.execute(
                """
                UPDATE jobs
                SET status = 'done', finished_at = now(), locked_at = NULL, locked_by = NULL, last_error = NULL
                WHERE id = $1 AND status = 'running' AND locked_by = $2
                """,
                job.id,
                self.worker_id,
            )

    async def _retry_or_fail(
        self, job: Job, spec: HandlerSpec | None, error: str, *, delay: float | None = None
    ) -> None:
        if job.attempts >= job.max_attempts:
            await self._mark_failed(job, error)
            return
        if delay is None:
            delay = spec.delay_for(job.attempts) if spec else 30.0
        await db.execute(
            """
            UPDATE jobs
            SET status = 'queued', run_at = now() + make_interval(secs => $3), locked_at = NULL, locked_by = NULL,
                last_error = $4
            WHERE id = $1 AND status = 'running' AND locked_by = $2
            """,
            job.id,
            self.worker_id,
            float(delay),
            error,
        )

    async def _mark_failed(self, job: Job, error: str) -> None:
        logger.error("job %s (%s) failed permanently after %d attempt(s): %s", job.id, job.kind, job.attempts, error)
        await db.execute(
            """
            UPDATE jobs SET status = 'failed', finished_at = now(), locked_at = NULL, locked_by = NULL, last_error = $3
            WHERE id = $1 AND status = 'running' AND locked_by = $2
            """,
            job.id,
            self.worker_id,
            error,
        )

    async def _release(self, job: Job) -> None:
        try:
            await db.execute(
                """
                UPDATE jobs
                SET status = 'queued', run_at = now(), locked_at = NULL, locked_by = NULL,
                    attempts = greatest(attempts - 1, 0)
                WHERE id = $1 AND status = 'running' AND locked_by = $2
                """,
                job.id,
                self.worker_id,
            )
        except Exception:
            logger.exception("could not release job %s; it will be requeued after the lock timeout", job.id)

    # -- heartbeat and lost workers --

    async def heartbeat(self) -> None:
        if self._running:
            await db.execute(
                """
                UPDATE jobs SET locked_at = now()
                WHERE id = ANY($1::uuid[]) AND status = 'running' AND locked_by = $2
                """,
                list(self._running),
                self.worker_id,
            )

    async def reap_lost(self) -> int:
        """Requeue (or fail, when out of attempts) running jobs whose worker stopped heartbeating."""
        return await reap_lost_jobs(self.lock_timeout)

    async def _maintenance_loop(self) -> None:
        interval = max(self.lock_timeout / 4, 0.05)
        while not self._stopping:
            await asyncio.sleep(interval)
            try:
                await self.heartbeat()
                await self.reap_lost()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("job maintenance error; retrying")

    # -- recurring tasks --

    async def _recurring_loop(self) -> None:
        await asyncio.sleep(1.0)  # let startup finish first
        next_try: dict[str, float] = {}
        while not self._stopping:
            now = time.monotonic()
            for spec in list(_RECURRING.values()):
                if now >= next_try.get(spec.name, 0.0):
                    next_try[spec.name] = now + spec.every
                    try:
                        await run_recurring(spec.name)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.exception("recurring task %s could not be started", spec.name)
            await asyncio.sleep(min(1.0, *(s.every for s in _RECURRING.values())) if _RECURRING else 1.0)


async def reap_lost_jobs(lock_timeout: float) -> int:
    return await db.execute_count(
        """
        UPDATE jobs
        SET status = CASE WHEN attempts >= max_attempts THEN 'failed' ELSE 'queued' END,
            finished_at = CASE WHEN attempts >= max_attempts THEN now() ELSE NULL END,
            run_at = now(), locked_at = NULL, locked_by = NULL,
            last_error = 'worker lost: no heartbeat'
        WHERE status = 'running' AND locked_at < now() - make_interval(secs => $1)
        """,
        float(lock_timeout),
    )


async def run_recurring(name: str, *, force: bool = False) -> bool:
    """Run one recurring task now if no process has run it within its interval. Returns True if it ran.

    `force=True` skips the interval check (tests, admin scripts). Errors are recorded, not raised.
    """
    spec = _RECURRING[name]
    won = await db.fetchval(
        """
        INSERT INTO recurring_tasks (name, last_run_at) VALUES ($1, now())
        ON CONFLICT (name) DO UPDATE SET last_run_at = now()
            WHERE $3 OR recurring_tasks.last_run_at IS NULL
               OR recurring_tasks.last_run_at <= now() - make_interval(secs => $2)
        RETURNING name
        """,
        name,
        spec.every * 0.8,  # processes tick on their own clocks; allow some slack
        force,
    )
    if won is None:
        return False
    status, error = "ok", None
    try:
        async with asyncio.timeout(spec.timeout):
            await spec.func()
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        status, error = "error", _short_error(exc)
        logger.error("recurring task %s failed: %s", name, error)
    await db.execute(
        "UPDATE recurring_tasks SET last_status = $2, last_error = $3, run_count = run_count + 1 WHERE name = $1",
        name,
        status,
        error,
    )
    return True


@recurring("jobs.prune", every=3600)
async def prune_finished_jobs() -> None:
    """Keep the table small: finished jobs for a week, failed ones for a month."""
    await db.execute(
        """
        DELETE FROM jobs
        WHERE (status IN ('done', 'cancelled') AND finished_at < now() - interval '7 days')
           OR (status = 'failed' AND finished_at < now() - interval '30 days')
        """
    )


# --------------------------------------------------------------------------------------------
# Process-wide worker (app lifespan) and test helper
# --------------------------------------------------------------------------------------------

_worker: JobWorker | None = None


def worker_running() -> bool:
    return _worker is not None


async def start_worker(**kwargs: Any) -> JobWorker:
    global _worker
    if _worker is None:
        _worker = JobWorker(**kwargs)
    await _worker.start()
    return _worker


async def stop_worker(*, timeout: float = 10.0) -> None:
    global _worker
    worker, _worker = _worker, None
    if worker is not None:
        await worker.stop(timeout=timeout)


async def drain(*, timeout: float = 10.0, wait_scheduled: bool = False) -> int:
    """Run queued jobs in this task until none are due. Returns how many runs happened.

    For tests and scripts. With `wait_scheduled=True` it also waits for jobs scheduled in the
    future (retries with backoff) until the queue is empty or `timeout` seconds pass.
    """
    worker = JobWorker(run_recurring=False, worker_id=f"drain:{os.getpid()}:{_stdlib_secrets.token_hex(3)}")
    deadline = time.monotonic() + timeout
    total = 0
    while True:
        ran = await worker.run_once()
        total += ran
        if ran:
            continue
        kinds = list(_HANDLERS)
        waiting = await db.fetchval(
            """
            SELECT count(*) FROM jobs
            WHERE kind = ANY($1::text[]) AND (status = 'running' OR (status = 'queued' AND ($2 OR run_at <= now())))
            """,
            kinds,
            wait_scheduled,
        )
        if not waiting:
            return total
        if time.monotonic() >= deadline:
            raise TimeoutError(f"drain: {waiting} job(s) still pending after {timeout:g}s")
        await asyncio.sleep(0.02)
