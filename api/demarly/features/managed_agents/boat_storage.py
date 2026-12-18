"""Persist Boat delete receipts with the tenant's VM binding across API container replacement."""

from uuid import UUID

from demarly import db

from .provider import ProviderError


class BoatDeletionStorage:
    def __init__(self, tenant_id: UUID) -> None:
        self.tenant_id = tenant_id

    async def get(self, sandbox_id: str) -> tuple[str | None, bool] | None:
        row = await db.fetchrow(
            """
            SELECT boat_delete_operation_id, boat_delete_confirmed FROM managed_agents
            WHERE tenant_id = $1 AND provider = 'boat' AND sandbox_id = $2
            """,
            self.tenant_id,
            sandbox_id,
        )
        if row is None:
            raise ProviderError("managed_binding_missing")
        return row["boat_delete_operation_id"], row["boat_delete_confirmed"]

    async def record(self, sandbox_id: str, operation_id: str | None, completed: bool) -> None:
        changed = await db.execute_count(
            """
            UPDATE managed_agents SET
                boat_delete_operation_id = coalesce(boat_delete_operation_id, $3),
                boat_delete_confirmed = boat_delete_confirmed OR $4
            WHERE tenant_id = $1 AND provider = 'boat' AND sandbox_id = $2
            """,
            self.tenant_id,
            sandbox_id,
            operation_id,
            completed,
        )
        if not changed:
            raise ProviderError("managed_binding_missing")
