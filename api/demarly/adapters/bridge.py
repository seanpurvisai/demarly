"""Offer a handoff to the next poll on an authenticated outbound bridge socket."""

from demarly.adapters.base import (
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


@register_adapter
class BridgeAdapter:
    type = "bridge"
    requires_link = True
    capabilities = AdapterCapabilities(
        can_wake=False, can_stream=True, can_cancel=True, reports_cost=True, keeps_session=False, can_ask=True
    )

    def config_schema(self) -> list[ConfigField]:
        return []

    async def test(self, ctx: AdapterTestContext) -> AdapterTestResult:
        if ctx.link and ctx.link["kind"] == "hermes":
            from demarly.adapters import vps_connector

            return await vps_connector.test(ctx)
        from demarly.features.bridge.service import agent_online

        online = (
            ctx.link is not None
            and ctx.agent is not None
            and await agent_online(ctx.tenant_id, ctx.link["id"], ctx.agent["id"])
        )
        return AdapterTestResult(online, "The harness is online." if online else "Start the bridge on your machine.")

    async def dispatch(self, ctx: DispatchContext) -> DispatchResult:
        if ctx.link and ctx.link["kind"] == "hermes":
            from demarly.adapters import vps_connector

            return await vps_connector.dispatch(ctx)
        if not ctx.link or ctx.link["kind"] != "bridge":
            return DispatchResult("failed", error="This agent needs an enrolled bridge link.")
        return DispatchResult("sent", output={"wake": "none", "detail": "Ready for the local bridge to collect."})

    async def stop(self, ctx: StopContext) -> StopResult:
        if ctx.link and ctx.link["kind"] == "hermes" and ctx.handoff:
            from demarly.adapters import vps_connector

            return await vps_connector.stop(ctx.tenant_id, ctx.handoff["id"])
        from demarly.features.bridge.service import stop_unassigned

        if ctx.handoff and await stop_unassigned(ctx.tenant_id, ctx.handoff["id"]):
            return StopResult(True, "Stopped before the bridge accepted the handoff.")
        return StopResult(False, "Stop requested. Waiting for the local bridge to confirm.")
