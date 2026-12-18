from demarly import db
from demarly.features.handoffs.states import ACCEPTED, NEEDS_INPUT, WORKING
from demarly.jobs import recurring

from . import runs, service
from .schemas import ONLINE


@recurring("vps.sweep", every=5)
async def sweep() -> None:
    stale = await db.fetch(
        """
        SELECT tenant_id, link_id, connection_id FROM vps_devices
        WHERE connection_id IS NOT NULL AND last_seen_at <= now() - make_interval(secs => $1) LIMIT 200
        """,
        ONLINE,
    )
    for row in stale:
        async with db.transaction():
            latest = await service.lock(row["tenant_id"], row["link_id"])
            if latest and (service.handoffs.utcnow() - latest["last_seen_at"]).total_seconds() >= ONLINE:
                await service.disconnect(row["tenant_id"], row["link_id"], row["connection_id"])
    expired = await db.fetch(
        """
        SELECT r.tenant_id, r.link_id, r.handoff_id FROM vps_runs r
        JOIN handoffs h ON h.tenant_id = r.tenant_id AND h.id = r.handoff_id
        WHERE r.lease_expires_at <= now() AND h.state = ANY($1::text[]) ORDER BY r.lease_expires_at LIMIT 200
        """,
        [ACCEPTED, WORKING, NEEDS_INPUT],
    )
    for row in expired:
        async with db.transaction():
            if await service.lock(row["tenant_id"], row["link_id"]):
                await runs.expire(service.Device(row["tenant_id"], row["link_id"]), row["handoff_id"])
    await db.execute("DELETE FROM vps_redemptions WHERE minute < now() - interval '10 minutes'")
