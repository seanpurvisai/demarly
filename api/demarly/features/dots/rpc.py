"""OpenAI's MCP Events methods on the existing authenticated Streamable HTTP endpoint."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

import mcp_types as types
from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp.server.lowlevel import Server
from mcp.shared.exceptions import MCPError
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from starlette.requests import Request

from demarly import net, secrets
from demarly.core.links import LinkContext

from . import service, webhook

Context = ServerRequestContext[Any, Any]


class MailboxFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent: str = Field(min_length=1, max_length=100)


class Delivery(BaseModel):
    mode: Literal["webhook"]
    url: str = Field(min_length=1, max_length=4096)
    secret: SecretStr | None = None


class SubscriptionRequest(BaseModel):
    name: Literal["demarly.dot.mailbox_updated"]
    arguments: MailboxFilter
    delivery: Delivery
    ttl_ms: int | None = Field(default=None, alias="ttlMs", gt=0, strict=True)


_DEFINITION = {
    "name": service.EVENT,
    "description": "A new handoff is ready for the named Demarly mailbox agent. Check its inbox for the work.",
    "delivery": ["webhook"],
    "inputSchema": {
        "type": "object",
        "properties": {"agent": {"type": "string", "description": "Agent public ID from demarly_register."}},
        "required": ["agent"],
        "additionalProperties": False,
    },
    "payloadSchema": {
        "type": "object",
        "properties": {"agent": {"type": "string"}, "handoff": {"type": "string"}},
        "required": ["agent", "handoff"],
        "additionalProperties": False,
    },
}


def _grant(ctx: Context, link: LinkContext) -> UUID | None:
    request = ctx.request
    if not isinstance(request, Request) or link.kind != "chatgpt" or service.WORK_SCOPE not in link.scopes:
        return None
    if "dots" not in request.app.state.discovered.features:
        return None
    return getattr(request.state, "demarly_oauth_grant_id", None)


async def _verify(tenant_id: UUID, key: UUID, url: str, signing_secret: str) -> datetime:
    now = datetime.now(UTC)
    stored = await service.stored_subscription(tenant_id, key)
    if stored and stored["expires_at"] > now and stored["verified_at"] > now - service.VERIFY_CACHE:
        try:
            current = service.credentials(stored)["current"]
        except secrets.SecretsError:
            current = None
        if current == signing_secret:
            return stored["verified_at"]
    try:
        verified = await webhook.verify(url, str(key), signing_secret)
    except TimeoutError:
        reason = "timeout"
    except webhook.CALLBACK_ERRORS:
        reason = "callback_unreachable"
    else:
        if verified:
            return datetime.now(UTC)
        reason = "challenge_failed"
    raise MCPError(code=-32015, message="Callback verification failed.", data={"reason": reason})


def install(server: Server[Any], link_of: Callable[[Context], LinkContext]) -> None:
    def authorized(ctx: Context) -> tuple[LinkContext, UUID]:
        link = link_of(ctx)
        grant = _grant(ctx, link)
        if grant is None:
            raise MCPError(code=-32601, message="MCP Events are unavailable for this connection.")
        return link, grant

    async def advertise(ctx: Context, next_handler: CallNext) -> HandlerResult:
        result = await next_handler(ctx)
        if (
            ctx.method in ("initialize", "server/discover")
            and isinstance(result, dict)
            and _grant(ctx, link_of(ctx)) is not None
        ):
            result["capabilities"]["events"] = {}
        return result

    async def list_events(ctx: Context, _params: types.RequestParams) -> dict:
        authorized(ctx)
        return {"events": [_DEFINITION]}

    async def change_subscription(ctx: Context, _params: types.RequestParams) -> dict:
        link, grant = authorized(ctx)
        try:
            params = SubscriptionRequest.model_validate(ctx.params)
            url = webhook.callback_url(params.delivery.url)
            secret = params.delivery.secret
            subscribing = ctx.method == "events/subscribe"
            if subscribing:
                if secret is None:
                    raise ValueError("A signing secret is required.")
                webhook.signing_key(secret.get_secret_value())
        except (ValidationError, ValueError, net.UnsafeUrlError):
            raise MCPError(code=-32602, message="Invalid event filters, callback URL or signing secret.") from None
        agent_id = await service.mailbox_agent(link, params.arguments.agent)
        if agent_id is None:
            if not subscribing:
                return {}
            raise MCPError(code=-32602, message="That mailbox agent is unavailable on this connection.")
        key = service.subscription_id(link, grant, agent_id, url)
        if not subscribing:
            await service.remove_subscription(link.tenant_id, key)
            return {}
        if not await service.grant_authorized(link, grant, agent_id):
            raise MCPError(code=-32602, message="This grant cannot monitor that agent.")
        assert secret is not None
        signing_secret = secret.get_secret_value()
        verified_at = await _verify(link.tenant_id, key, url, signing_secret)
        expires = await service.save_subscription(
            link, grant, agent_id, key, url, signing_secret, params.ttl_ms, verified_at
        )
        if expires is None:
            raise MCPError(code=-32602, message="This grant can no longer monitor that agent.")
        return {"id": str(key), "refreshBefore": expires.isoformat(), "cursor": None, "truncated": False}

    server.middleware.append(advertise)
    server.add_request_handler("events/list", types.RequestParams, list_events)
    server.add_request_handler("events/subscribe", types.RequestParams, change_subscription)
    server.add_request_handler("events/unsubscribe", types.RequestParams, change_subscription)
