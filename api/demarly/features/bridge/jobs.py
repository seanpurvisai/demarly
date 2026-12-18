from demarly import db
from demarly.jobs import recurring

from . import runs, service
from .schemas import ONLINE


@recurring("bridge.sweep", every=10)
async def sweep() -> None:
    stale_devices = await db.fetch(
        """
        SELECT tenant_id, link_id FROM bridge_devices
        WHERE connection_id IS NOT NULL AND last_seen_at <= now() - make_interval(secs => $1)
        LIMIT 200
        """,
        ONLINE,
    )
    for row in stale_devices:
        async with db.transaction():
            current = await service.locked_device(service.Device(row["tenant_id"], row["link_id"], ""))
            if current and not current["online"]:
                await service.disconnect(row["tenant_id"], row["link_id"], current["connection_id"])
    stale_runs = await db.fetch(
        """
        SELECT tenant_id, link_id, handoff_id FROM bridge_runs
        WHERE mcp_token_id IS NOT NULL AND lease_expires_at <= now()
        ORDER BY lease_expires_at LIMIT 200
        """,
    )
    for row in stale_runs:
        device = service.Device(row["tenant_id"], row["link_id"], "")
        async with db.transaction():
            if await service.locked_device(device):
                await runs.expire(device, row["handoff_id"])
