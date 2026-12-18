"""The routing job: one stored user message goes to the router."""

from __future__ import annotations

from uuid import UUID

from demarly.jobs import Job, job_handler

from . import service


# Two attempts: the second only happens when the process died mid-routing, so a router must be
# safe to call twice for the same message (create handoffs with idempotency_key "msg:<message id>").
@job_handler("desk.route", max_attempts=2, timeout=180)
async def route(job: Job) -> None:
    await service.run_routing(job.tenant_id, UUID(job.payload["thread_id"]), UUID(job.payload["message_id"]))
