"""Mailbox adapter: the agent collects its work from Demarly instead of being called.

A handoff for a mailbox agent is "sent" by making it visible in the agent's inbox (the
`handoff_inbox` MCP tool). Optionally Demarly wakes the agent with one POST to a webhook the user
pasted on the link; the payload carries ids only, never task content. Everything else (accept,
progress, questions, the result) comes back through the MCP tools in
`demarly.features.handoffs.tools`.

Wake (docs/ARCHITECTURE.md, "Mailbox specification"):

    POST <agent_links.wake.url>
    Authorization: Bearer <secret "link/<link id>/wake_key">
    {"schema": "demarly.wake.v1", "kind": "inbox_updated" | "verify" | "revoked",
     "link": "<link public id>", "agent": "<agent name>", "handoff": "<handoff public id>" | null,
     "correlation": "<id>"}

At most 4 KiB, sent once, never retried. HTTP 200 means delivered, 4xx means rejected, anything
else (other statuses, timeouts, connection errors) is unknown. The request goes through
`demarly.net.safe_client()`: HTTPS only, except localhost in the local build.

Stop is honest: Demarly cannot stop a mailbox agent. `stop` reports `confirmed=False`; the engine
keeps the handoff in `stop_requested` until the agent's next call acknowledges it or the stop
window lapses.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

import httpx

from demarly import db
from demarly import secrets as secret_store
from demarly.adapters.base import (
    AdapterCapabilities,
    AdapterCheck,
    AdapterTestContext,
    AdapterTestResult,
    ConfigField,
    DispatchContext,
    DispatchResult,
    StopContext,
    StopResult,
    register_adapter,
)
from demarly.features.doorbell import service as doorbell
from demarly.features.dots import service as dot_events
from demarly.ids import new_public_id
from demarly.net import UnsafeUrlError, check_url, safe_client

logger = logging.getLogger("demarly.adapters.mailbox")

WAKE_SCHEMA = "demarly.wake.v1"
WAKE_MAX_BYTES = 4096
WAKE_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
SEEN_RECENTLY = timedelta(hours=24)
STOP_MESSAGE = "Stop requested. The agent may still be working in its own app."

WakeKind = Literal["inbox_updated", "verify", "revoked"]
WakeStatus = Literal["delivered", "rejected", "unknown", "none"]


@dataclass(frozen=True)
class WakeResult:
    status: WakeStatus
    delivered: bool | None  # True = HTTP 200, False = refused, None = not known (or no wake configured)
    detail: str
    http_status: int | None = None
    correlation: str | None = None


def wake_url(link: dict[str, Any] | None) -> str | None:
    if not link:
        return None
    url = (link.get("wake") or {}).get("url")
    return url.strip() if isinstance(url, str) and url.strip() else None


def doorbell_wake(agent: dict[str, Any] | None) -> bool:
    return bool(agent and (agent.get("adapter_config") or {}).get("wake") == "doorbell")


def wake_key_name(link_id: UUID | str) -> str:
    return f"link/{link_id}/wake_key"


def wake_payload(*, kind: WakeKind, link_public_id: str, agent: str, handoff: str | None, correlation: str) -> bytes:
    body = {
        "schema": WAKE_SCHEMA,
        "kind": kind,
        "link": link_public_id,
        "agent": agent,
        "handoff": handoff,
        "correlation": correlation,
    }
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


async def send_wake(
    tenant_id: UUID,
    link: dict[str, Any] | None,
    *,
    agent: str,
    handoff: str | None = None,
    kind: WakeKind = "inbox_updated",
    correlation: str | None = None,
    routine: tuple[str, str] | None = None,
) -> WakeResult:
    """POST one wake to the link's webhook and classify the answer. One attempt; never raises."""
    url = routine[0] if routine else wake_url(link)
    if link is None or url is None:
        return WakeResult("none", None, "No wake is configured. The agent will see this when it next checks its inbox.")
    correlation = correlation or new_public_id("wk")
    body = wake_payload(
        kind=kind, link_public_id=link["public_id"], agent=agent, handoff=handoff, correlation=correlation
    )
    if len(body) > WAKE_MAX_BYTES:
        return WakeResult(
            "rejected", False, "The wake was not sent: its payload would exceed 4 KiB.", None, correlation
        )
    headers = {"Content-Type": "application/json"}
    key = routine[1] if routine else await secret_store.get_secret(tenant_id, wake_key_name(link["id"]))
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        async with safe_client(timeout=WAKE_TIMEOUT) as client:
            response = await client.post(url, content=body, headers=headers)
    except UnsafeUrlError as exc:
        return WakeResult("rejected", False, f"The wake was not sent: {exc.message}", None, correlation)
    except httpx.HTTPError as exc:
        return WakeResult(
            "unknown",
            None,
            f"The wake could not be confirmed ({type(exc).__name__}). It is not sent again automatically.",
            None,
            correlation,
        )
    status = response.status_code
    if status == 200:
        return WakeResult("delivered", True, "The webhook received the wake request.", status, correlation)
    if 400 <= status < 500:
        return WakeResult(
            "rejected",
            False,
            f"The wake was rejected (HTTP {status}). The agent will see this when it next checks its inbox.",
            status,
            correlation,
        )
    return WakeResult(
        "unknown",
        None,
        f"The wake could not be confirmed (HTTP {status}). It is not sent again automatically.",
        status,
        correlation,
    )


@register_adapter
class MailboxAdapter:
    type = "mailbox"
    # A mailbox can wake through a configured webhook or the per-agent doorbell.
    capabilities = AdapterCapabilities(
        can_wake=True,
        can_stream=False,
        can_cancel=False,
        reports_cost=False,
        keeps_session=False,
        can_ask=True,
    )
    requires_link = True  # the link carries the credential and the inbox

    def capabilities_for(self, agent: dict[str, Any] | None, link: dict[str, Any] | None) -> AdapterCapabilities:
        can_wake = link is not None and (doorbell_wake(agent) or wake_url(link) is not None)
        return replace(self.capabilities, can_wake=can_wake)

    def config_schema(self) -> list[ConfigField]:
        return [
            ConfigField(
                key="max_active_handoffs",
                label="Handoffs at a time",
                type="number",
                default=1,
                hint="How many handoffs this agent works on at once. Others wait in the queue.",
            )
        ]

    async def test(self, ctx: AdapterTestContext) -> AdapterTestResult:
        link = ctx.link
        if link is None:
            check = AdapterCheck("link", False, "This agent is not connected through a link yet.")
            return AdapterTestResult(False, check.message, (check,))
        checks: list[AdapterCheck] = []
        active = link["status"] == "active"
        checks.append(
            AdapterCheck(
                "link",
                active,
                "The link is active."
                if active
                else f"The link is {link['status']}. It becomes active the first time the agent connects.",
            )
        )
        seen: datetime | None = link.get("last_seen_at")
        recent = seen is not None and datetime.now(UTC) - seen <= SEEN_RECENTLY
        if seen is None:
            seen_message = "The agent has never connected to Demarly through this link."
        else:
            minutes = max(0, int((datetime.now(UTC) - seen).total_seconds() // 60))
            seen_message = f"Last seen {minutes} minute(s) ago." if recent else "Not seen in the last 24 hours."
        checks.append(AdapterCheck("seen", recent, seen_message))

        url = wake_url(link)
        details: dict[str, Any] = {"wake_url": url, "wake_key": False, "last_seen_at": seen}
        if doorbell_wake(ctx.agent):
            status = await doorbell.session_status(ctx.tenant_id, ctx.agent["id"])
            ready = bool(status and not status["attention"])
            details["doorbell_ready"] = ready
            checks.append(AdapterCheck(
                "wake", True, "Browser doorbell configured." if ready else doorbell.RingResult(
                    "needs_attention", status["attention"] if status else None,
                ).detail,
            ))
        elif url is None:
            checks.append(
                AdapterCheck("wake", True, "No wake URL: the agent picks handoffs up when it checks its inbox.")
            )
        else:
            has_key = await secret_store.get_secret(ctx.tenant_id, wake_key_name(link["id"])) is not None
            details["wake_key"] = has_key
            try:
                check_url(url)
            except UnsafeUrlError as exc:
                checks.append(AdapterCheck("wake", False, f"The wake URL cannot be used: {exc.message}"))
            else:
                checks.append(
                    AdapterCheck(
                        "wake",
                        True,
                        "Wake URL set, with a bearer key." if has_key else "Wake URL set, without a bearer key.",
                    )
                )
        ok = all(check.ok for check in checks)
        message = "The mailbox is connected." if ok else next(c.message for c in checks if not c.ok)
        return AdapterTestResult(ok, message, tuple(checks), details)

    async def dispatch(self, ctx: DispatchContext) -> DispatchResult:
        from demarly.features.agents.delivery import routine_for_link

        if ctx.link is None:
            return DispatchResult(
                "failed",
                error="This agent is not connected through a link, so it has no inbox.",
                error_code="no_link",
                retryable=True,
            )
        # Commit inbox visibility and Dot wake jobs together, before any receiver can react.
        sent = {"state": "sent", "reason": "Placed in the agent's inbox."}
        if doorbell_wake(ctx.agent):
            await ctx.on_event("state", sent)
            result = await doorbell.ring(ctx.tenant_id, ctx.agent["id"], ctx.link["id"], ctx.handoff["id"])
            status = {"submitted": "delivered", "needs_attention": "rejected", "uncertain": "unknown"}[result.outcome]
            return DispatchResult("sent", output={"wake": status, "detail": result.detail})
        if dot_events.eligible_link(ctx.link):
            async with db.transaction():
                await ctx.on_event("state", sent)
                queued = await dot_events.enqueue_wakes(ctx.tenant_id, ctx.link["id"], ctx.handoff["id"])
            if queued:
                return DispatchResult("sent", output={"wake": "none", "detail": "A Dot wake event is queued."})
        else:
            await ctx.on_event("state", sent)
        routine = await routine_for_link(ctx.tenant_id, ctx.link["id"]) if ctx.link["kind"] == "grok" else None
        wake = await send_wake(
            ctx.tenant_id, ctx.link, agent=ctx.agent["public_id"] if routine else ctx.agent["name"],
            handoff=ctx.handoff["public_id"], kind="inbox_updated", routine=routine,
        )
        output: dict[str, Any] = {"wake": wake.status, "detail": wake.detail, "correlation": wake.correlation}
        if wake.http_status is not None:
            output["http_status"] = wake.http_status
        return DispatchResult("sent", delivered=wake.delivered, output=output)

    async def stop(self, ctx: StopContext) -> StopResult:
        return StopResult(confirmed=False, message=STOP_MESSAGE)

    async def nudge(self, ctx: StopContext, reason: str) -> None:
        """Something new waits on an open handoff (an answer, a follow-up, a stop): one wake."""
        from demarly.features.agents.delivery import routine_for_link

        if doorbell_wake(ctx.agent) or ctx.link is None:
            return
        routine = await routine_for_link(ctx.tenant_id, ctx.link["id"]) if ctx.link["kind"] == "grok" else None
        if not routine and wake_url(ctx.link) is None:
            return
        result = await send_wake(
            ctx.tenant_id, ctx.link, agent=ctx.agent["public_id"] if routine else ctx.agent["name"],
            handoff=ctx.handoff["public_id"], kind="inbox_updated", routine=routine,
        )
        logger.info("mailbox nudge (%s) for handoff %s: %s", reason, ctx.handoff["public_id"], result.status)
