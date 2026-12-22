from demarly.errors import ApiError
from demarly.mcp.registry import McpContext, McpToolError, mcp_tool

from . import connect_service, delivery
from .connect_schemas import ConfirmScheduleArgs, ConfirmWakeArgs, RegisterArgs, ReportGrokWakeArgs


@mcp_tool(
    name="demarly_register",
    scope=None,
    title="Register with Demarly",
    description=(
        "Register this agent on the owner-authorized setup link. Optionally report a display name. "
        "Returns the stable agent_public_id to use as the agent filter in handoff_inbox."
    ),
    read_only=False,
)
async def demarly_register(ctx: McpContext, args: RegisterArgs) -> dict:
    try:
        return await connect_service.register(ctx.link, args.display_name)
    except ApiError as exc:
        raise McpToolError(exc.code, exc.message) from exc


@mcp_tool(
    name="demarly_confirm_wake",
    title="Verify Grok Bot delivery",
    scope="handoffs:work",
    description="Confirm a current Grok Bot verify webhook with its exact correlation value.",
    read_only=False,
)
async def demarly_confirm_wake(ctx: McpContext, args: ConfirmWakeArgs) -> dict:
    return await delivery.confirm_wake(ctx.link, args.correlation)


@mcp_tool(
    name="demarly_confirm_schedule",
    title="Confirm Grok Bot schedule",
    scope="handoffs:work",
    description=(
        "After saving a Grok Bot routine that runs every 10 minutes, confirm its registered agent ID and "
        "interval_seconds=600. Use the returned schedule_id as schedule_check_id in scheduled inbox calls only."
    ),
    read_only=False,
)
async def demarly_confirm_schedule(ctx: McpContext, args: ConfirmScheduleArgs) -> dict:
    return await delivery.confirm_grok_schedule(ctx.link, args.agent, args.interval_seconds)


@mcp_tool(
    name="demarly_report_grok_wake",
    title="Report Grok Bot delivery settings",
    scope="handoffs:work",
    description=(
        "For this Grok Bot's schedule_id, privately send webhook={url,key} from your webhook routine, or "
        "webhook=null if you cannot read both values. Report once. Keep the schedule running and never put "
        "the credentials in a chat reply. Demarly independently tests the webhook."
    ),
    read_only=False,
)
async def demarly_report_grok_wake(ctx: McpContext, args: ReportGrokWakeArgs) -> dict:
    return await delivery.report_grok_wake(ctx.link, args.schedule_id, args.webhook)
