"""Evidence for delivery modes on a registered connect attempt."""

import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from demarly import db, net, secrets
from demarly.core.links import LinkContext
from demarly.errors import BadRequest, Conflict
from demarly.mcp.oauth.service import grant_id_of
from demarly.mcp.registry import McpToolError

from . import connect_service as attempts
from . import service
from .connect_schemas import ConnectAttempt, DeliveryChoice, RoutineWake, VerifiedDelivery

TEST_PREFIX = "connect-delivery:"
DOT_TEST_PREFIX = f"{TEST_PREFIX}dot:"


async def _bound(tenant_id: UUID, attempt_id: UUID) -> dict:
    row = await attempts._sync(await attempts._require(tenant_id, attempt_id))
    if not attempts._is_bound(row, row["link_id"], row["agent_id"]):
        raise Conflict("Register the agent before testing delivery.", code="registration_closed")
    return row


async def _start(
    row: dict, kind: str, *, subscription: UUID | None = None, registering_agent: UUID | None = None
) -> dict:
    if row["phase"] == "testing_wake":
        raise Conflict("A delivery test is already running.", code="delivery_check_in_progress")
    if row["proof_kind"] == "browser" and kind != "browser":
        await _disable_doorbell(row)
    baseline = "checks_on_schedule" if row["delivery_mode"] == "checks_on_schedule" else row["fallback_mode"]
    if baseline == "unverified" and row["product"] in attempts.PULL_PRODUCTS:
        baseline = "checks_when_asked"
    await db.execute(
        """
        UPDATE connect_attempts SET proof_kind = $3, fallback_mode = $4, dot_subscription_id = $5,
            test_handoff_id = NULL, test_receipt_at = NULL, routine_correlation = NULL
        WHERE tenant_id = $1 AND id = $2
        """,
        row["tenant_id"],
        row["id"],
        kind,
        baseline,
        subscription,
    )
    active_mode = (
        "checks_on_schedule"
        if kind == "grok" and baseline == "checks_on_schedule" and _schedule_current(row)
        else None
    )
    return await attempts._advance(
        row, "testing_wake", check_id=uuid4(), agent_id=registering_agent, mode=active_mode
    )


async def _test_handoff(row: dict) -> None:
    from demarly.features.handoffs import service as handoffs

    check = row["delivery_check_id"]
    item = await handoffs.create_handoff(
        row["tenant_id"],
        agent_id=row["agent_id"],
        title="Demarly delivery test",
        brief=f"This is a connection test. Return exactly {check} as the result summary. Do no other work.",
        idempotency_key=f"{TEST_PREFIX}{row['proof_kind']}:{check}",
    )
    await db.execute(
        "UPDATE connect_attempts SET test_handoff_id = $3 WHERE tenant_id = $1 AND id = $2",
        row["tenant_id"],
        row["id"],
        item["id"],
    )


async def fallback(row: dict, error: str | None = None, *, disconnected: bool = False) -> dict:
    from demarly.features.handoffs import service as handoffs
    from demarly.features.handoffs.states import OPEN_STATES

    tenant_id = row["tenant_id"]
    if row["phase"] == "testing_wake" and row["test_handoff_id"]:
        item_state = await db.fetchval(
            "SELECT state FROM handoffs WHERE tenant_id = $1 AND id = $2", tenant_id, row["test_handoff_id"]
        )
        if item_state in OPEN_STATES:
            await handoffs.cancel_handoff(tenant_id, row["test_handoff_id"])
    await db.execute(
        """
        UPDATE connect_attempts SET proof_kind = NULL, routine_correlation = NULL
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id,
        row["id"],
    )
    if row["proof_kind"] == "browser":
        await _disable_doorbell(row)
    mode = row["fallback_mode"]
    if disconnected or mode == "unverified":
        return await attempts._advance(row, "failed", error_code=error)
    if mode == "checks_on_schedule" and not _schedule_current(row):
        mode = "checks_when_asked"
    return await attempts._advance(row, "connected", mode=mode, error_code=error)


async def _disable_doorbell(row: dict) -> None:
    await db.execute(
        """
        UPDATE agents SET adapter_config = adapter_config - 'wake'
        WHERE tenant_id = $1 AND id = $2 AND link_id = $3 AND adapter_config->>'wake' = 'doorbell'
        """,
        row["tenant_id"],
        row["agent_id"],
        row["link_id"],
    )


def _schedule_current(row: dict) -> bool:
    last = row["schedule_check_in_at"] or row["grok_schedule_claimed_at"]
    interval = row["schedule_interval_seconds"]
    return bool(last and interval and last > datetime.now(UTC) - timedelta(seconds=interval * 2.5))


async def reconcile(row: dict) -> dict:
    """Evaluate committed transport and agent evidence without holding a transport lock."""
    from demarly.features.doorbell import service as doorbell
    from demarly.features.dots import service as dots

    tenant_id, kind = row["tenant_id"], row["proof_kind"]
    if kind == "dot" and not await dots.subscription_active(
        tenant_id, row["link_id"], row["agent_id"], row["dot_subscription_id"]
    ):
        return await fallback(row, "dot_subscription_inactive")
    if kind == "browser":
        session = await doorbell.session_status(tenant_id, row["agent_id"])
        if not session or session["attention"] or session["revision"] != row["proof_session_revision"]:
            return await fallback(row, "doorbell_unavailable")
    if row["phase"] != "testing_wake" or not row["test_handoff_id"]:
        return row
    item = await db.fetchrow(
        "SELECT * FROM handoffs WHERE tenant_id = $1 AND id = $2 AND agent_id = $3 AND link_id = $4",
        tenant_id,
        row["test_handoff_id"],
        row["agent_id"],
        row["link_id"],
    )
    if not item or item["state"] in ("failed", "expired", "cancelled", "stop_requested"):
        return await fallback(row, "delivery_test_failed")
    if item["state"] != "done":
        return row
    expected = str(row["delivery_check_id"])
    if (
        not item["accepted_at"]
        or item["finished_at"] > row["delivery_check_expires_at"]
        or (item["result"] or {}).get("summary", "").strip() != expected
    ):
        return await fallback(row, "delivery_test_failed")
    if kind == "dot":
        received = row["test_receipt_at"]
    elif kind == "browser":
        received = await db.fetchval(
            "SELECT true FROM doorbell_rings WHERE tenant_id = $1 AND handoff_id = $2 AND outcome = 'submitted'",
            tenant_id,
            item["id"],
        )
    elif kind == "vps_mailbox":
        received = await db.fetchval(
            "SELECT true FROM vps_nudges WHERE tenant_id = $1 AND link_id = $2 AND handoff_id = $3",
            tenant_id,
            row["link_id"],
            item["id"],
        )
    else:
        received = row["test_receipt_at"]
    if not received:
        return row
    mode = "wakes_via_browser" if kind == "browser" else "wakes_on_handoff"
    return await attempts._advance(row, "connected", mode=mode)


async def start_dot(link: LinkContext, grant: UUID, agent_id: UUID, subscription: UUID) -> None:
    row = await db.fetchrow(f"{attempts._ATTEMPTS} AND c.link_id = $2", link.tenant_id, link.link_id)
    if not row or not attempts._is_bound(row, link.link_id, agent_id) or row["product"] != "openai_dot":
        return
    row = await attempts._sync(row)
    if row["proof_kind"] or row["phase"] == "testing_wake" or row["delivery_mode"] == "wakes_on_handoff":
        return
    if row["registration_grant_id"] == grant:
        await _test_handoff(await _start(row, "dot", subscription=subscription))


async def authorize_dot_test(link: LinkContext, handoff_id: UUID) -> None:
    from demarly.features.dots import service as dots

    row = await db.fetchrow(
        """
        SELECT agent_id, dot_subscription_id FROM connect_attempts
        WHERE tenant_id = $1 AND link_id = $2 AND test_handoff_id = $3 AND registration_grant_id = $4
          AND proof_kind = 'dot' AND phase = 'testing_wake' AND delivery_check_expires_at > now()
        """,
        link.tenant_id,
        link.link_id,
        handoff_id,
        grant_id_of(link),
    )
    if not row or not await dots.subscription_active(
        link.tenant_id, link.link_id, row["agent_id"], row["dot_subscription_id"]
    ):
        raise McpToolError("not_found", "This delivery test is unavailable on this connection.")


async def start_vps(row: dict, harness: str, *, registering_agent: UUID | None = None) -> dict:
    kind = "vps_hermes" if harness == "hermes" else "vps_mailbox"
    testing = await _start(row, kind, registering_agent=registering_agent)
    await _test_handoff(testing)
    return testing


async def grok_test(tenant_id: UUID, attempt_id: UUID, body: RoutineWake) -> ConnectAttempt:
    routine = _routine_credentials(body)
    async with db.transaction():
        await service.lock_roster(tenant_id)
        row = await _bound(tenant_id, attempt_id)
        if row["product"] != "grok_bot":
            raise Conflict("Routine webhooks are available for Grok Bot.", code="delivery_not_supported")
        row, correlation = await _start_grok_test(row, routine)
    return await _send_grok_test(row, correlation, routine)


def _routine_credentials(body: RoutineWake) -> tuple[str, str]:
    url, key = body.url.get_secret_value(), body.key.get_secret_value()
    net.check_url(url)
    if not key.isascii() or not key.isprintable() or key.strip() != key:
        raise BadRequest("Enter the routine's webhook key.")
    return url, key


async def _start_grok_test(row: dict, routine: tuple[str, str]) -> tuple[dict, UUID]:
    row = await _start(row, "grok")
    correlation = uuid4()
    await db.execute(
        """
        UPDATE connect_attempts SET routine_ciphertext = $3, routine_correlation = $4
        WHERE tenant_id = $1 AND id = $2
        """,
        row["tenant_id"],
        row["id"],
        secrets.encrypt(json.dumps(routine)),
        correlation,
    )
    return row, correlation


async def _send_grok_test(row: dict, correlation: UUID, routine: tuple[str, str]) -> ConnectAttempt:
    from demarly.adapters.mailbox import send_wake

    # Commit first. The Bot can call MCP synchronously while the webhook is being admitted.
    tenant_id, attempt_id = row["tenant_id"], row["id"]
    link = {"id": row["link_id"], "public_id": row["link_public_id"]}
    result = await send_wake(
        tenant_id, link, agent=row["agent_public_id"], kind="verify", correlation=str(correlation), routine=routine
    )
    if result.status == "rejected":
        async with db.transaction():
            await service.lock_roster(tenant_id)
            current = await attempts._require(tenant_id, attempt_id)
            if current["delivery_check_id"] == row["delivery_check_id"]:
                await fallback(current, "routine_rejected")
    return await attempts.get_attempt(tenant_id, attempt_id)


async def _grok_binding(link: LinkContext) -> dict:
    row = await db.fetchrow(f"{attempts._ATTEMPTS} AND c.link_id = $2", link.tenant_id, link.link_id)
    if not row or row["product"] != "grok_bot" or not attempts._is_bound(row, link.link_id, row["agent_id"]):
        raise McpToolError("grok_setup_unavailable", "Use the Demarly connection for this registered Grok Bot.")
    return await attempts._sync(row)


async def confirm_grok_schedule(link: LinkContext, agent: str, interval_seconds: int) -> dict:
    tenant_id = link.tenant_id
    async with db.transaction():
        await service.lock_roster(tenant_id)
        row = await _grok_binding(link)
        if row["agent_public_id"] != agent:
            raise McpToolError("grok_setup_unavailable", "Use the registered agent ID for this connection.")
        if row["grok_schedule_claimed_at"] is not None:
            # A lost response or a repair can recover the ID without marking another check-in.
            return {"schedule_id": str(row["schedule_id"]), "interval_seconds": row["schedule_interval_seconds"]}
        schedule_id = uuid4()
        await db.execute(
            """
            UPDATE connect_attempts SET schedule_id = $3, schedule_interval_seconds = $4,
                schedule_check_in_at = NULL, grok_schedule_claimed_at = clock_timestamp(),
                grok_wake_reported = false, fallback_mode = 'checks_on_schedule', updated_at = clock_timestamp()
            WHERE tenant_id = $1 AND id = $2
            """,
            tenant_id,
            row["id"],
            schedule_id,
            interval_seconds,
        )
        if row["phase"] in ("connected", "failed") and row["delivery_mode"] in (
            "unverified", "checks_when_asked", "checks_on_schedule"
        ):
            await attempts._advance(row, "connected", mode="checks_on_schedule")
        else:
            await attempts._publish(tenant_id, await attempts._require(tenant_id, row["id"]))
    return {"schedule_id": str(schedule_id), "interval_seconds": interval_seconds}


async def report_grok_wake(link: LinkContext, schedule_id: UUID, webhook: RoutineWake | None) -> dict:
    async with db.transaction():
        await service.lock_roster(link.tenant_id)
        row = await _grok_binding(link)
        if (
            row["grok_schedule_claimed_at"] is None
            or row["schedule_id"] != schedule_id
            or row["grok_wake_reported"]
            or row["phase"] != "connected"
            or row["delivery_mode"] in ("wakes_on_handoff", "wakes_via_browser")
        ):
            raise McpToolError("wake_report_unavailable", "There is no open wake setup for this schedule.")
        try:
            routine = _routine_credentials(webhook) if webhook is not None else None
        except (BadRequest, net.UnsafeUrlError) as exc:
            raise McpToolError(
                "invalid_routine_credentials", "The routine needs a valid webhook address and key."
            ) from exc
        await db.execute(
            "UPDATE connect_attempts SET grok_wake_reported = true WHERE tenant_id = $1 AND id = $2",
            link.tenant_id,
            row["id"],
        )
        if routine is None:
            return {"status": "unavailable"}
        row, correlation = await _start_grok_test(row, routine)
    result = await _send_grok_test(row, correlation, routine)
    return {"status": "testing" if result.phase == "testing_wake" else result.delivery_mode}


async def confirm_wake(link: LinkContext, correlation: UUID) -> dict:
    from demarly.features.handoffs.service import kick_agent_queue

    async with db.transaction():
        await service.lock_roster(link.tenant_id)
        row = await db.fetchrow(f"{attempts._ATTEMPTS} AND c.link_id = $2", link.tenant_id, link.link_id)
        if (
            row
            and attempts._is_bound(row, link.link_id, row["agent_id"])
            and row["phase"] == "testing_wake"
            and row["proof_kind"] == "grok"
            and row["routine_correlation"] == correlation
            and row["delivery_check_expires_at"] > datetime.now(UTC)
        ):
            await db.execute(
                "UPDATE connect_attempts SET routine_correlation = NULL WHERE tenant_id = $1 AND id = $2",
                link.tenant_id,
                row["id"],
            )
            await attempts._advance(row, "connected", mode="wakes_on_handoff")
            await kick_agent_queue(link.tenant_id, row["agent_id"])
            return {"confirmed": True}
    raise McpToolError("wake_confirmation_unavailable", "There is no current matching wake request on this link.")


async def routine_for_link(tenant_id: UUID, link_id: UUID) -> tuple[str, str] | None:
    value = await db.fetchval(
        """
        SELECT c.routine_ciphertext FROM connect_attempts c
        JOIN agents a ON a.tenant_id = c.tenant_id AND a.id = c.agent_id AND a.link_id = c.link_id
        JOIN agent_links l ON l.tenant_id = c.tenant_id AND l.id = c.link_id
        WHERE c.tenant_id = $1 AND c.link_id = $2 AND c.phase = 'connected' AND c.proof_kind = 'grok'
          AND c.delivery_mode = 'wakes_on_handoff' AND l.status IN ('pending', 'active')
          AND 'handoffs:work' = ANY(l.scopes)
        """,
        tenant_id,
        link_id,
    )
    if value is None:
        return None
    try:
        url, key = json.loads(secrets.decrypt(value))
    except secrets.SecretsError:
        return None
    return url, key


async def choose(tenant_id: UUID, attempt_id: UUID, body: DeliveryChoice) -> ConnectAttempt:
    from demarly.features.doorbell import service as doorbell

    if (body.interval_seconds is not None) != (body.mode == "checks_on_schedule"):
        raise BadRequest("Provide an interval only when testing a schedule.")
    async with db.transaction():
        await service.lock_roster(tenant_id)
        row = await _bound(tenant_id, attempt_id)
        if row["product"] not in attempts.PULL_PRODUCTS:
            raise Conflict("This agent does not support that delivery mode.", code="delivery_not_supported")
        if body.mode == "wakes_via_browser":
            session = await doorbell.session_status(tenant_id, row["agent_id"])
            if not session or session["attention"] or not await doorbell.enable(tenant_id, row["agent_id"]):
                raise Conflict("Save a signed-in doorbell session first.", code="doorbell_unavailable")
            row = await _start(row, "browser")
            await db.execute(
                "UPDATE connect_attempts SET proof_session_revision = $3 WHERE tenant_id = $1 AND id = $2",
                tenant_id,
                row["id"],
                session["revision"],
            )
            await _test_handoff(row)
            return attempts._view(row)
        schedule_id = uuid4() if body.mode == "checks_on_schedule" else None
        await db.execute(
            """
            UPDATE connect_attempts SET schedule_id = $3, schedule_interval_seconds = $4,
                schedule_check_in_at = NULL, grok_schedule_claimed_at = NULL, fallback_mode = 'checks_when_asked'
            WHERE tenant_id = $1 AND id = $2
            """,
            tenant_id,
            attempt_id,
            schedule_id,
            body.interval_seconds,
        )
        row = await fallback({**row, "fallback_mode": "checks_when_asked"})
        return attempts._view(row)


async def schedule_check_in(link: LinkContext, agent_id: UUID, schedule_id: UUID) -> None:
    tenant_id = link.tenant_id
    async with db.transaction():
        await service.lock_roster(tenant_id)
        row = await db.fetchrow(f"{attempts._ATTEMPTS} AND c.link_id = $2", tenant_id, link.link_id)
        if not row or not attempts._is_bound(row, link.link_id, agent_id) or row["schedule_id"] != schedule_id:
            raise McpToolError("schedule_unavailable", "This scheduled inbox check is unavailable on this link.")
        now, previous = datetime.now(UTC), row["schedule_check_in_at"]
        interval = row["schedule_interval_seconds"]
        tolerance = max(60, interval // 5)
        elapsed = (now - previous).total_seconds() if previous else None
        if elapsed is not None and elapsed < interval - tolerance:
            return
        verified = row["grok_schedule_claimed_at"] is not None or (
            elapsed is not None and elapsed <= interval + tolerance
        )
        mode: VerifiedDelivery = "checks_on_schedule" if verified else "checks_when_asked"
        await db.execute(
            """
            UPDATE connect_attempts SET schedule_check_in_at = $3, fallback_mode = $4
            WHERE tenant_id = $1 AND id = $2
            """,
            tenant_id,
            row["id"],
            now,
            mode,
        )
        if row["phase"] == "connected" and row["delivery_mode"] in ("checks_when_asked", "checks_on_schedule"):
            await attempts._advance(row, "connected", mode=mode)
        elif row["phase"] == "testing_wake" and row["delivery_mode"] == "checks_on_schedule":
            await db.execute(
                """
                UPDATE connect_attempts SET delivery_verified_at = $3, updated_at = clock_timestamp()
                WHERE tenant_id = $1 AND id = $2
                """,
                tenant_id,
                row["id"],
                now,
            )
            await attempts._publish(tenant_id, await attempts._require(tenant_id, row["id"]))
