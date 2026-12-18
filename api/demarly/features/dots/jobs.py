"""Deliver one reference-only wake with bounded retries and a stable event ID."""

from datetime import UTC, datetime
from uuid import UUID

from demarly import db, net, secrets
from demarly.jobs import Job, JobFailed, JobRetry, job_handler

from . import service, webhook


@job_handler(service.JOB_KIND, max_attempts=4, timeout=15)
async def deliver(job: Job) -> None:
    key = UUID(job.payload["subscription"])
    target = await service.delivery_target(job.tenant_id, UUID(job.payload["handoff"]), key, job.payload["attempt"])
    if target is None:
        return
    event = {
        "eventId": f"evt_{job.id.hex}",
        "name": service.EVENT,
        "timestamp": target["sent_at"].isoformat(),
        "data": {"agent": target["agent_public_id"], "handoff": target["public_id"]},
        "cursor": None,
    }
    try:
        values = service.credentials(target)
    except secrets.SecretsError:
        raise JobFailed("Dot signing credentials could not be read.") from None
    keys = [webhook.signing_key(values["current"])]
    if "previous" in values and datetime.fromisoformat(values["previous_until"]) > datetime.now(UTC):
        keys.append(webhook.signing_key(values["previous"]))
    try:
        code = await webhook.send(target["callback_url"], str(key), event, keys)
    except net.UnsafeUrlError:
        raise JobFailed("Dot callback is no longer a safe public HTTPS address.") from None
    except webhook.CALLBACK_ERRORS:
        raise JobRetry("Dot callback did not acknowledge the event.") from None
    if 200 <= code < 300:
        await db.execute(
            """
            UPDATE connect_attempts SET test_receipt_at = clock_timestamp()
            WHERE tenant_id = $1 AND test_handoff_id = $2 AND dot_subscription_id = $3
              AND proof_kind = 'dot' AND phase = 'testing_wake' AND delivery_check_expires_at > now()
            """,
            job.tenant_id,
            UUID(job.payload["handoff"]),
            key,
        )
        return
    if code == 410:
        await service.remove_subscription(job.tenant_id, key, updated_at=target["updated_at"])
    if code in (408, 429) or 500 <= code < 600:
        raise JobRetry(f"Dot callback returned HTTP {code}.")
    raise JobFailed(f"Dot callback returned HTTP {code}.")
