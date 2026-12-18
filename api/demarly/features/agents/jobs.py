from demarly import db
from demarly.jobs import recurring

from . import connect_service


@recurring("agents.connect_attempts", every=10)
async def reconcile_connect_attempts() -> None:
    tenants = await db.fetch(
        """
        SELECT DISTINCT tenant_id FROM connect_attempts WHERE phase = ANY($1::text[]) OR
            (phase = 'connected' AND (proof_kind IN ('dot', 'browser') OR delivery_mode = 'checks_on_schedule'))
        """,
        connect_service.ACTIVE_PHASES,
    )
    for row in tenants:
        await connect_service.reconcile_tenant(row["tenant_id"])
