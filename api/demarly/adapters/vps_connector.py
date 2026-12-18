"""VPS delivery behind the existing bridge adapter slot."""

from demarly import db
from demarly.adapters.base import AdapterTestContext, AdapterTestResult, DispatchContext, DispatchResult, StopResult
from demarly.features.vps_connector.schemas import ONLINE


async def test(ctx: AdapterTestContext) -> AdapterTestResult:
    online = ctx.agent and await db.fetchval(
        """
        SELECT true FROM vps_devices d JOIN agent_links l ON l.tenant_id = d.tenant_id AND l.id = d.link_id
        WHERE d.tenant_id = $1 AND d.link_id = $2 AND d.agent_id = $3 AND l.status = 'active'
          AND d.connection_id IS NOT NULL AND d.last_seen_at > now() - make_interval(secs => $4)
        """,
        ctx.tenant_id,
        ctx.link["id"],
        ctx.agent["id"],
        ONLINE,
    )
    return AdapterTestResult(bool(online), "The VPS connector is online." if online else "Start the VPS connector.")


async def dispatch(ctx: DispatchContext) -> DispatchResult:
    matched = await db.fetchval(
        "SELECT true FROM vps_devices WHERE tenant_id = $1 AND link_id = $2 AND agent_id = $3 AND harness = 'hermes'",
        ctx.tenant_id,
        ctx.link["id"],
        ctx.agent["id"],
    )
    if not matched:
        return DispatchResult("failed", error="This agent needs an enrolled VPS connector.")
    return DispatchResult("sent", output={"wake": "none", "detail": "Ready for the connected VPS to collect."})


async def stop(tenant_id, handoff_id) -> StopResult:
    assigned = await db.fetchval(
        "SELECT true FROM vps_runs WHERE tenant_id = $1 AND handoff_id = $2",
        tenant_id,
        handoff_id,
    )
    if not assigned:
        return StopResult(True, "Stopped before the VPS took the handoff.")
    return StopResult(False, "Waiting for Hermes to confirm the stop.")
