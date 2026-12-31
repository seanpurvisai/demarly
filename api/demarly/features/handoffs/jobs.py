"""Job handlers and the recurring sweep of the handoff engine."""

from __future__ import annotations

from uuid import UUID

from demarly.jobs import Job, JobRetry, job_handler, recurring

from . import dispatch, managed_runs
from .states import LEASE_CAP

# A streaming adapter follows the run to its end inside this job, so the job may live as long as a
# lease can. The attempt count is small on purpose: a rerun never sends again (see dispatch.py).
_DISPATCH_TIMEOUT = LEASE_CAP.total_seconds() + 3600


@job_handler("handoffs.dispatch", max_attempts=3, timeout=_DISPATCH_TIMEOUT, backoff=2.0, backoff_max=30.0)
async def dispatch_handoff(job: Job) -> None:
    await dispatch.run_dispatch(job.tenant_id, UUID(job.payload["handoff_id"]), job_id=job.id)


# A legacy Boat runtime can need a release install before replaying its first new-model handoff.
@job_handler(managed_runs.JOB_KIND, max_attempts=600, timeout=420, backoff=2.0, backoff_max=30.0)
async def sync_managed_run(job: Job) -> None:
    if not await managed_runs.sync_once(job.tenant_id, UUID(job.payload["handoff_id"])):
        raise JobRetry("The managed run is still open.", delay=2.0)


@job_handler(dispatch.STOP_CHECK_JOB, max_attempts=40, timeout=10, backoff=2.0, backoff_max=30.0)
async def check_http_stop(job: Job) -> None:
    if not await dispatch.check_http_stop(job.tenant_id, UUID(job.payload["handoff_id"]), job.payload["scope"]):
        raise JobRetry("The HTTP stop is still pending.")


@job_handler("handoffs.nudge", max_attempts=1, timeout=60)
async def nudge_agent(job: Job) -> None:
    await dispatch.nudge(job.tenant_id, UUID(job.payload["handoff_id"]), str(job.payload.get("reason") or ""))


@recurring("handoffs.sweep", every=30, timeout=120)
async def sweep() -> None:
    """Leases (accept window, 2-hour lease, 24-hour cap, stop window), interrupted sends and queues.
    All state is in the database, so the sweep picks up where it left off after a restart."""
    await dispatch.sweep()
