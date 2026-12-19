"""Owner connection attempts and the link-authenticated registration slot."""

import json
import re
from datetime import UTC, datetime
from uuid import UUID, uuid4

from demarly import db, secrets
from demarly.activity import log_activity
from demarly.auth import Principal
from demarly.core import links
from demarly.errors import Conflict, NotFound
from demarly.events import TOPIC_TENANT, publish
from demarly.ids import new_public_id
from demarly.mcp.oauth.service import grant_id_of
from demarly.mcp.registry import McpToolError

from . import link_service, service, setup
from .connect_schemas import ConnectAttempt, ConnectCreate, ConnectPhase, VerifiedDelivery
from .schemas import TERMINAL_PRODUCTS, LinkCreate

REGISTRATION_PHASES = ("waiting", "authorized", "checking_tools")
ACTIVE_PHASES = (*REGISTRATION_PHASES, "testing_wake")
_USABLE_LINK = {"pending", "active"}
_DELIVERY_LABELS = {
    "unverified": "Delivery verification pending",
    "wakes_on_handoff": "Wakes on handoff",
    "checks_on_schedule": "Checks on a schedule",
    "checks_when_asked": "Checks when asked",
    "wakes_via_browser": "Wakes via Demarly's browser",
}
_DELIVERY_MODES = _DELIVERY_LABELS.keys() - {"unverified"}
VPS_PRODUCTS = {"hermes", "openclaw", "custom"}
PULL_PRODUCTS = VPS_PRODUCTS - {"hermes"} | {"openai_dot", "grok_bot", "claude_duet", "muse"} | TERMINAL_PRODUCTS
DEFAULT_SCOPES = ("handoffs:work", "kb:read", "connectors:read")

_ATTEMPTS = """
    SELECT c.*, l.public_id AS link_public_id, l.kind AS link_kind, l.auth_mode,
           l.status AS link_status, l.last_seen_at AS link_seen_at, l.scopes AS link_scopes,
           a.public_id AS agent_public_id, a.link_id AS bound_link_id,
           s.expires_at AS subscription_expires_at
    FROM connect_attempts c
    JOIN agent_links l ON l.tenant_id = c.tenant_id AND l.id = c.link_id
    LEFT JOIN agents a ON a.tenant_id = c.tenant_id AND a.id = c.agent_id
    LEFT JOIN event_subscriptions s ON s.tenant_id = c.tenant_id AND s.id = c.dot_subscription_id
    WHERE c.tenant_id = $1
"""


def _view(row: dict, *, owner: bool = True) -> ConnectAttempt:
    url = link_service.mcp_url(row["link_public_id"])
    message = setup.registration_message(row["product"], url, row["agent_public_id"])
    steps = setup.setup_steps(row["link_kind"], url)
    commands = None
    if row["product"] in TERMINAL_PRODUCTS and row["auth_mode"] == "oauth":
        commands, steps = setup.terminal_setup(row["product"], url, row["link_public_id"])
    elif row["product"] in VPS_PRODUCTS:
        steps = "Copy the setup message into a private chat with the agent that can access your VPS."
        if row["pairing_message_ciphertext"]:
            if row["pairing_expires_at"] <= datetime.now(UTC):
                message = "The VPS pairing code expired. Request a fresh code in Demarly."
            elif owner:
                message = json.loads(secrets.decrypt(row["pairing_message_ciphertext"]))["message"]
            else:
                message = "Open this attempt as the owner to retrieve the VPS setup message."
        elif row["agent_id"] is None:
            message = "Pair the VPS connector using the setup message from Demarly."
    label = _DELIVERY_LABELS[row["delivery_mode"]]
    if (
        row["product"] == "grok_bot"
        and row["delivery_mode"] == "checks_on_schedule"
        and row["schedule_interval_seconds"] == 600
    ):
        label = "Checks every 10 minutes"
    return ConnectAttempt.model_validate(
        {
            **row,
            "mcp_url": url,
            "terminal_commands": commands,
            "setup_steps": steps,
            "setup_message": message,
            "delivery_label": label,
        }
    )


async def _require(tenant_id: UUID, attempt_id: UUID) -> dict:
    row = await db.fetchrow(f"{_ATTEMPTS} AND c.id = $2", tenant_id, attempt_id)
    if row is None:
        raise NotFound("Connection attempt not found.")
    return row


async def _publish(tenant_id: UUID, row: dict) -> ConnectAttempt:
    view = _view(row, owner=False)
    await publish(tenant_id, TOPIC_TENANT, {"attempt": view.model_dump(mode="json")}, event="connect_attempt")
    return view


async def _advance(
    row: dict,
    phase: ConnectPhase,
    *,
    error_code: str | None = None,
    agent_id: UUID | None = None,
    check_id: UUID | None = None,
    mode: VerifiedDelivery | None = None,
) -> dict:
    tenant_id, attempt_id = row["tenant_id"], row["id"]
    await db.execute(
        """
        UPDATE connect_attempts SET
            phase = $3::text, phase_timestamps = phase_timestamps || jsonb_build_object($3::text, clock_timestamp()),
            updated_at = clock_timestamp(), error_code = $4,
            agent_id = coalesce($5::uuid, agent_id),
            registered_at = CASE WHEN $5::uuid IS NOT NULL THEN clock_timestamp() ELSE registered_at END,
            delivery_check_id = $6::uuid,
            delivery_check_expires_at = CASE WHEN $6::uuid IS NOT NULL THEN clock_timestamp() + interval '5 min' END,
            delivery_mode = coalesce($7::text, 'unverified'),
            delivery_verified_at = CASE
                WHEN $7::text = 'checks_on_schedule' AND grok_schedule_claimed_at IS NOT NULL
                    THEN schedule_check_in_at
                WHEN $7::text IS NOT NULL THEN clock_timestamp()
            END,
            pairing_message_ciphertext = CASE WHEN $5::uuid IS NULL AND $3 NOT IN ('failed', 'expired')
                THEN pairing_message_ciphertext END
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id,
        attempt_id,
        phase,
        error_code,
        agent_id,
        check_id,
        mode,
    )
    result = await _require(tenant_id, attempt_id)
    await _publish(tenant_id, result)
    return result


async def _close_slot(row: dict, phase: ConnectPhase, error_code: str) -> dict:
    tenant_id, link_id = row["tenant_id"], row["link_id"]
    if row["link_status"] != "revoked":
        link = await links.revoke_link(tenant_id, link_id)
        await link_service._save_wake(tenant_id, link_id, None)
        await link_service._publish_link(tenant_id, link)
    return await _advance(row, phase, error_code=error_code)


async def _sync(row: dict, *, authenticated: bool = False) -> dict:
    from . import delivery

    tenant_id, link_id = row["tenant_id"], row["link_id"]
    now = datetime.now(UTC)
    if row["phase"] in ("connected", "testing_wake") and not _is_bound(row, link_id, row["agent_id"]):
        if row["proof_kind"]:
            return await delivery.fallback(row, "link_inactive", disconnected=True)
        return await _advance(row, "failed", error_code="link_inactive")
    if row["phase"] == "testing_wake":
        if row["delivery_check_expires_at"] <= now:
            if row["proof_kind"]:
                return await delivery.fallback(row, "delivery_check_expired")
            return await _advance(row, "failed", error_code="delivery_check_expired")
        if row["proof_kind"]:
            return await delivery.reconcile(row)
    if row["phase"] == "connected" and row["proof_kind"]:
        return await delivery.reconcile(row)
    if row["delivery_mode"] == "checks_on_schedule" and not delivery._schedule_current(row):
        return await _advance(row, "connected", mode="checks_when_asked", error_code="schedule_missed")
    if (
        row["phase"] == "connected"
        and row["delivery_mode"] == "unverified"
        and not row["error_code"]
        and row["product"] in PULL_PRODUCTS
        and _is_bound(row, link_id, row["agent_id"])
    ):
        return await _advance(row, "connected", mode="checks_when_asked")
    if row["phase"] not in REGISTRATION_PHASES:
        return row
    if row["expires_at"] <= now:
        return await _close_slot(row, "expired", "attempt_expired")
    if row["link_status"] not in _USABLE_LINK:
        return await _close_slot(row, "failed", "link_inactive")
    if row["phase"] == "waiting" and row["product"] not in VPS_PRODUCTS:
        authorized = (
            authenticated
            or row["link_seen_at"] is not None
            or await db.fetchval(
                """
            SELECT EXISTS (SELECT 1 FROM oauth_grants
                WHERE tenant_id = $1 AND link_id = $2 AND status = 'active' AND code_used_at IS NOT NULL)
            """,
                tenant_id,
                link_id,
            )
        )
        if authorized:
            return await _advance(row, "authorized")
    return row


async def record_consent_rejection(tenant_id: UUID, link_id: UUID) -> None:
    async with db.transaction():
        await service.lock_roster(tenant_id)
        row = await db.fetchrow(f"{_ATTEMPTS} AND c.link_id = $2 AND c.phase = 'waiting'", tenant_id, link_id)
        if row is None or (await _sync(row))["phase"] != "waiting":
            return

        # This is a retryable error on the same slot, so keep its phase and registration deadline.
        await db.execute(
            """
            UPDATE connect_attempts SET error_code = 'consent_rejected', updated_at = clock_timestamp()
            WHERE tenant_id = $1 AND id = $2
            """,
            tenant_id,
            row["id"],
        )
        await _publish(tenant_id, await _require(tenant_id, row["id"]))


async def create_attempt(
    principal: Principal, body: ConnectCreate, *, label: str | None = None, scopes: list[str] | None = None
) -> ConnectAttempt:
    from demarly.features.vps_connector import service as vps

    tenant_id = principal.tenant_id
    product = {"grok": "grok_bot", "bridge": "custom"}.get(body.product, body.product)
    previous_link_id = None
    async with db.transaction():
        await service.lock_roster(tenant_id)
        if body.reconnect_agent_id is not None:
            agent = await service.agent_view(tenant_id, body.reconnect_agent_id)
            adapter = "bridge" if product == "hermes" else "mailbox"
            if agent.is_orchestrator or agent.adapter_type != adapter or agent.product != product:
                raise Conflict("Select the product of the mailbox agent.", code="agent_incompatible")
            previous_link_id = agent.link_id
            existing = await db.fetchrow(
                f"{_ATTEMPTS} AND c.reconnect_agent_id = $2 AND c.phase = ANY($3::text[])",
                tenant_id,
                agent.id,
                REGISTRATION_PHASES,
            )
            if existing and (await _sync(existing))["phase"] in REGISTRATION_PHASES:
                raise Conflict("This card already has a connection attempt.", code="reconnect_in_progress")
        label = label or setup.PRODUCT_LABELS[product]
        # The existing grant policy provides workspace-wide knowledge read and per-app read by default.
        link = await link_service.create_link(
            principal,
            LinkCreate(
                kind=setup.product_kind(product),
                label=label,
                scopes=list(DEFAULT_SCOPES) if scopes is None else scopes,
                auth_mode=setup.product_auth_mode(product),
            ),
            connect_defaults=scopes is None,
        )
        attempt_id = await db.fetchval(
            """
            INSERT INTO connect_attempts (tenant_id, link_id, product, reconnect_agent_id, previous_link_id)
            VALUES ($1, $2, $3, $4, $5) RETURNING id
            """,
            tenant_id,
            link.id,
            product,
            body.reconnect_agent_id,
            previous_link_id,
        )
        if product in VPS_PRODUCTS:
            await vps.enroll_attempt(tenant_id, link.id, product, body.release)
        row = await _require(tenant_id, attempt_id)
        await _publish(tenant_id, row)
        return _view(row)


async def get_attempt(tenant_id: UUID, attempt_id: UUID) -> ConnectAttempt:
    async with db.transaction():
        await service.lock_roster(tenant_id)
        return _view(await _sync(await _require(tenant_id, attempt_id)))


async def grok_attempt_for_agent(tenant_id: UUID, agent_id: UUID) -> ConnectAttempt:
    async with db.transaction():
        await service.lock_roster(tenant_id)
        row = await db.fetchrow(
            f"{_ATTEMPTS} AND c.agent_id = $2 AND c.link_id = a.link_id AND c.product = 'grok_bot'",
            tenant_id,
            agent_id,
        )
        if row and _is_bound(row, row["link_id"], agent_id):
            return _view(await _sync(row))
    raise NotFound("This Grok Bot has no active connection.")


async def list_active(tenant_id: UUID) -> list[ConnectAttempt]:
    async with db.transaction():
        await service.lock_roster(tenant_id)
        rows = await db.fetch(
            f"{_ATTEMPTS} AND c.phase = ANY($2::text[]) ORDER BY c.created_at DESC, c.id DESC",
            tenant_id,
            ACTIVE_PHASES,
        )
        current = [await _sync(row) for row in rows]
        return [_view(row) for row in current if row["phase"] in ACTIVE_PHASES]


async def reconcile_tenant(tenant_id: UUID) -> None:
    async with db.transaction():
        await service.lock_roster(tenant_id)
        rows = await db.fetch(
            f"""
            {_ATTEMPTS} AND (c.phase = ANY($2::text[]) OR
                (c.phase = 'connected' AND
                    (c.proof_kind IN ('dot', 'browser') OR c.delivery_mode = 'checks_on_schedule')))
            """,
            tenant_id,
            ACTIVE_PHASES,
        )
        for row in rows:
            await _sync(row)


async def cancel_attempt(tenant_id: UUID, attempt_id: UUID) -> ConnectAttempt:
    from . import delivery

    async with db.transaction():
        await service.lock_roster(tenant_id)
        row = await _sync(await _require(tenant_id, attempt_id))
        if row["phase"] in REGISTRATION_PHASES:
            row = await _close_slot(row, "failed", "cancelled")
        elif row["phase"] == "testing_wake":
            row = (
                await delivery.fallback(row, "cancelled")
                if row["proof_kind"]
                else await _advance(row, "failed", error_code="cancelled")
            )
        return _view(row)


async def _new_agent(tenant_id: UUID, link_id: UUID, product: str, name: str) -> UUID:
    orchestrator = await service.ensure_orchestrator(tenant_id)
    candidate, suffix = name, 2
    while await db.fetchval(
        "SELECT 1 FROM agents WHERE tenant_id = $1 AND lower(name) = lower($2) AND archived_at IS NULL",
        tenant_id, candidate,
    ):
        candidate = f"{name} ({suffix})"
        suffix += 1
    return await db.fetchval(
        """
        INSERT INTO agents (tenant_id, public_id, link_id, name, adapter_type, adapter_config, reports_to)
        VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING id
        """,
        tenant_id,
        new_public_id("agt"),
        link_id,
        candidate,
        "bridge" if product == "hermes" else "mailbox",
        {"product": product},
        orchestrator["id"],
    )


async def _consume(row: dict, display_name: str | None, device: dict | None) -> dict:
    from . import delivery

    tenant_id, link_id, product = row["tenant_id"], row["link_id"], row["product"]
    agent_id = row["reconnect_agent_id"]
    if agent_id is None:
        label = device["label"] if device else setup.PRODUCT_LABELS[product]
        agent_id = await _new_agent(tenant_id, link_id, product, display_name or label)
        action = "agent.created"
    else:
        current = await service.get_agent(tenant_id, agent_id)
        adapter = "bridge" if product == "hermes" else "mailbox"
        if current is None or current["link_id"] != row["previous_link_id"] or current["adapter_type"] != adapter:
            return await _close_slot(row, "failed", "agent_changed")
        if (await service.agent_view(tenant_id, agent_id)).product != product:
            return await _close_slot(row, "failed", "agent_changed")
        await db.execute(
            """
            UPDATE agents SET link_id = $3,
                adapter_config = (adapter_config - 'wake') || jsonb_build_object('product', $4::text)
            WHERE tenant_id = $1 AND id = $2
            """,
            tenant_id,
            agent_id,
            link_id,
            product,
        )
        action = "agent.reconnected"
    row = await _advance(row, "checking_tools")
    agent = await service.agent_view(tenant_id, agent_id)
    await log_activity(
        tenant_id, actor_type="link", actor_id=link_id, action=action, entity_type="agent", entity_id=agent_id
    )
    await service._publish_agent(tenant_id, agent)
    await link_service._publish_link(tenant_id, await link_service.require_link(tenant_id, link_id))
    if device:
        return await delivery.start_vps(row, device["harness"], registering_agent=agent_id)
    mode = "checks_when_asked" if product in PULL_PRODUCTS else None
    return await _advance(row, "connected", agent_id=agent_id, mode=mode)


def _is_bound(row: dict, link_id: UUID, agent_id: UUID | None) -> bool:
    return (
        agent_id is not None
        and row["registered_at"] is not None
        and row["agent_id"] == agent_id
        and row["link_id"] == row["bound_link_id"] == link_id
        and row["link_status"] in _USABLE_LINK
        and (row["product"] == "hermes" or "handoffs:work" in row["link_scopes"])
    )


async def register(link: links.LinkContext, display_name: str | None) -> dict:
    from demarly.features.vps_connector import service as vps

    tenant_id, link_id = link.tenant_id, link.link_id
    grant_id = grant_id_of(link)
    async with db.transaction():
        await service.lock_roster(tenant_id)
        row = await db.fetchrow(f"{_ATTEMPTS} AND c.link_id = $2", tenant_id, link_id)
        if row is None:
            raise McpToolError("registration_unavailable", "Start a connection attempt in Demarly first.")
        row = await _sync(row, authenticated=True)
        device = None
        if row["product"] in VPS_PRODUCTS and (row["phase"] in REGISTRATION_PHASES or row["agent_id"]):
            device = await vps.paired_registration(link)
        elif row["product"] != "hermes" and "handoffs:work" not in link.scopes:
            raise McpToolError("forbidden", "This setup link requires handoffs:work.")
        if (
            row["product"] == "openai_dot"
            and grant_id
            and row["registration_grant_id"] is None
            and (row["phase"] in REGISTRATION_PHASES or _is_bound(row, link_id, row["agent_id"]))
        ):
            await db.execute(
                "UPDATE connect_attempts SET registration_grant_id = $3 WHERE tenant_id = $1 AND id = $2",
                tenant_id,
                row["id"],
                grant_id,
            )
        if row["phase"] in REGISTRATION_PHASES:
            row = await _consume(row, display_name, device)
        if _is_bound(row, link_id, row["agent_id"]):
            if device:
                await vps.bind_registration(row, device)
            return {"agent_public_id": row["agent_public_id"], "product": row["product"]}
    # Commit expiry or failure before reporting it to the MCP caller.
    raise McpToolError("registration_closed", "This registration is closed. Start a new connection attempt in Demarly.")


async def begin_delivery_check(tenant_id: UUID, attempt_id: UUID, *, link_id: UUID, agent_id: UUID) -> ConnectAttempt:
    async with db.transaction():
        await service.lock_roster(tenant_id)
        row = await _sync(await _require(tenant_id, attempt_id))
        if _is_bound(row, link_id, agent_id):
            if row["phase"] == "testing_wake" and row["proof_kind"]:
                raise Conflict("A vendor delivery test is already running.", code="delivery_check_in_progress")
            if row["phase"] != "testing_wake":
                await db.execute(
                    "UPDATE connect_attempts SET proof_kind = NULL WHERE tenant_id = $1 AND id = $2",
                    tenant_id,
                    attempt_id,
                )
                row = await _advance(row, "testing_wake", check_id=uuid4())
            return _view(row)
    raise Conflict("The registered agent is no longer bound to this link.", code="registration_closed")


async def finish_delivery_check(
    tenant_id: UUID,
    attempt_id: UUID,
    *,
    link_id: UUID,
    agent_id: UUID,
    check_id: UUID,
    mode: VerifiedDelivery | None = None,
    error_code: str | None = None,
) -> bool:
    if (mode is None) == (error_code is None):
        raise ValueError("Supply one verified delivery mode or error code.")
    if mode is not None and mode not in _DELIVERY_MODES:
        raise ValueError("Unknown verified delivery mode.")
    if error_code is not None and not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", error_code):
        raise ValueError("Use a snake_case delivery error code.")
    async with db.transaction():
        await service.lock_roster(tenant_id)
        row = await db.fetchrow(f"{_ATTEMPTS} AND c.id = $2", tenant_id, attempt_id)
        if row is None or row["proof_kind"] or not _is_bound(row, link_id, agent_id):
            return False
        row = await _sync(row)
        if row["delivery_check_id"] != check_id or row["phase"] != "testing_wake":
            return False
        await _advance(row, "connected" if mode else "failed", mode=mode, error_code=error_code)
        return True
