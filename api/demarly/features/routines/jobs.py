"""Scheduler tick, run dispatch and outcome sync for routines."""

from __future__ import annotations

from uuid import UUID

from demarly.jobs import Job, job_handler, recurring

from . import service


@recurring("routines.tick", every=15, timeout=60)
async def tick() -> None:
    """Start due routines. Several processes may call this; claiming is `FOR UPDATE SKIP LOCKED`."""
    await service.tick()


@recurring("routines.sync", every=15, timeout=60)
async def sync() -> None:
    await service.refresh_runs()


@job_handler(service.RUN_JOB, max_attempts=3, timeout=120, backoff=2.0, backoff_max=30.0)
async def run_routine(job: Job) -> None:
    await service.dispatch_run(job.tenant_id, UUID(job.payload["run_id"]))
