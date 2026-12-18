"""Boat-managed dispatch. VM ownership and durable event projection live in their feature packages."""

from __future__ import annotations

from .base import (
    AdapterCapabilities,
    AdapterTestContext,
    AdapterTestResult,
    ConfigField,
    DispatchContext,
    DispatchResult,
    StopContext,
    StopResult,
    register_adapter,
)

ADAPTER_TYPE = "boat_managed"


@register_adapter
class BoatManagedAdapter:
    type = ADAPTER_TYPE
    capabilities = AdapterCapabilities(
        can_wake=True, can_stream=True, can_cancel=True, reports_cost=False, keeps_session=True, can_ask=False
    )

    def config_schema(self) -> list[ConfigField]:
        return []

    async def test(self, ctx: AdapterTestContext) -> AdapterTestResult:
        return AdapterTestResult(False, "Check the runtime from the managed agent's details.")

    async def dispatch(self, ctx: DispatchContext) -> DispatchResult:
        from demarly.features.handoffs.managed_runs import submit

        return await submit(ctx.tenant_id, ctx.handoff["id"])

    async def stop(self, ctx: StopContext) -> StopResult:
        from demarly.features.handoffs.managed_runs import cancel_remote

        return await cancel_remote(ctx.tenant_id, ctx.handoff["id"])
