"""Computer status, screen start, screenshots, live views and the control lease.

Every owner call takes the tenant from the verified principal. The screen proxy takes it from a
sealed capability and re-checks it against this table on every request.

Control follows Rakazo's rule: one person at a time holds an exclusive, expiring control lease,
renewed by the open view. Take control is refused while the agent is working on a handoff, so a
person and the agent never drive the same screen at once. The reverse is enforced by dispatch:
while a person holds control, a queued handoff to the agent is held (`user_holds_control`,
`lock_user_control`) and starts once control is handed back or the lease expires.

Both directions serialize on the `agent_computers` row lock. `take_control` holds it while it
checks for an agent that is working or has a run reserved; the dispatch claim holds it while it
checks for a live lease and reserves the run. Whichever commits first decides, so a run can never
start in the gap between a person taking control and the agent being told to work.

A lease can only be renewed on a running screen. A VM transition revokes all open views and a
screen known to be stopped (its VM stopped, or the provider reports its desktop stopped) drops the
lease at once. A failed or ambiguous provider call never drops it: the lease then simply expires.
Every write that follows a slow provider call names the screen generation it observed, so a late
result never stops or overwrites a newer screen session.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from demarly import db
from demarly.activity import log_activity
from demarly.auth import Principal
from demarly.errors import ApiError, Conflict, Forbidden, NotFound, Unavailable
from demarly.events import TOPIC_TENANT, publish
from demarly.features.managed_agents import service as managed

from .capability import ScreenCapability, issue, seal
from .provider import SCREEN_HEIGHT, SCREEN_WIDTH, ComputerProvider, ProviderError, get_computer_provider
from .schemas import ComputerStatus, ControlInfo, LiveView

CONTROL_LEASE = timedelta(minutes=5)
# A slow remote start should not spawn another command for each tab polling this process.
_STARTING: set[tuple[UUID, UUID, int]] = set()

_ROW_SQL = """
    SELECT c.*, m.state AS vm_state, m.sandbox_id, m.provider, a.status AS agent_status, a.name AS agent_name
    FROM agent_computers c
    JOIN managed_agents m ON m.tenant_id = c.tenant_id AND m.agent_id = c.agent_id
    JOIN agents a ON a.tenant_id = c.tenant_id AND a.id = c.agent_id AND a.archived_at IS NULL
    WHERE c.tenant_id = $1 AND c.agent_id = $2
"""

MESSAGES = {
    "unavailable": "The screen is not available with the current compute provider.",
    "stopped": "Its computer is stopped. Start it to see the screen.",
    "booting": "Starting the screen.",
    "running": "Live.",
    "error": "The screen could not start.",
}

# Why a screen is in the error state, in plain words. Codes come from the computer provider.
ERROR_MESSAGES = {
    "desktop_tools_missing": "This computer lacks the screen tools (x11vnc, websockify, noVNC) "
    "and Demarly could not install them.",
    "desktop_tools_install_failed": "Installing the screen tools on this computer did not finish. "
    "Reconnect to try again.",
    "screen_tools_upload_failed": "Sending the screen tools to this computer did not finish. Reconnect to try again.",
    "screen_tools_digest_mismatch": "The screen tools did not arrive intact. Reconnect to try again.",
    "invalid_screen_tools": "This Demarly server's screen tools bundle is unusable.",
    "desktop_start_failed": "The screen tools are installed but the screen did not start. Reconnect to try again.",
}


def _now() -> datetime:
    return datetime.now(UTC)


async def _row(tenant: UUID, agent: UUID, *, lock: bool = False) -> dict[str, Any]:
    query = _ROW_SQL + (" FOR UPDATE OF c" if lock else "")
    if row := await db.fetchrow(query, tenant, agent):
        return dict(row)
    await db.execute(
        """
        INSERT INTO agent_computers (tenant_id, agent_id)
        SELECT m.tenant_id, m.agent_id FROM managed_agents m
        JOIN agents a ON a.tenant_id = m.tenant_id AND a.id = m.agent_id AND a.archived_at IS NULL
        WHERE m.tenant_id = $1 AND m.agent_id = $2
        ON CONFLICT DO NOTHING
        """,
        tenant,
        agent,
    )
    row = await db.fetchrow(query, tenant, agent)
    if row is None:
        raise NotFound("Agent not found.", code="agent_not_found")
    return dict(row)


def _control_live(row: dict[str, Any]) -> bool:
    return (
        row["control_holder"] == "user" and row["control_expires_at"] is not None and row["control_expires_at"] > _now()
    )


def _provider(row: dict[str, Any]) -> ComputerProvider | None:
    return get_computer_provider(row["provider"], row["tenant_id"])


def _derive(row: dict[str, Any], provider: ComputerProvider | None) -> str:
    vm = row["vm_state"]
    if provider is None or vm in ("deleting", "deleted"):
        return "unavailable"
    if vm in ("provisioning", "starting"):
        return "booting"
    if vm in ("stopped", "stopping"):
        return "stopped"
    if vm == "failed":
        return "error"
    return row["state"]


def to_status(row: dict[str, Any], provider: ComputerProvider | None, principal: Principal) -> ComputerStatus:
    state = _derive(row, provider)
    if _control_live(row):
        mine = row["control_user_id"] == principal.user_id
        control = ControlInfo(
            holder="you" if mine else "someone_else",
            lease_id=row["control_lease_id"] if mine else None,
            expires_at=row["control_expires_at"] if mine else None,
        )
    else:
        control = ControlInfo(holder="none")
    working = row["agent_status"] == "working"
    message = MESSAGES[state]
    if state == "unavailable" and row["vm_state"] in ("deleting", "deleted"):
        message = "This agent's computer is being deleted."
    elif state == "booting" and row["vm_state"] in ("provisioning", "starting"):
        message = "Its computer is starting."
    elif state == "stopped" and row["vm_state"] == "ready":
        message = "The screen is off. Start it to watch this computer."
    elif state == "error" and row["vm_state"] == "failed":
        message = "Its computer needs attention. See the runtime controls above."
    elif state == "error" and row["error_code"] in ERROR_MESSAGES:
        message = ERROR_MESSAGES[row["error_code"]]
    return ComputerStatus(
        agent_id=row["agent_id"],
        provider=row["provider"] if provider is not None else None,
        state=state,  # type: ignore[arg-type]
        vm_state=row["vm_state"],
        screen_available=state == "running",
        screen_width=SCREEN_WIDTH,
        screen_height=SCREEN_HEIGHT,
        control=control,
        agent_working=working,
        can_take_control=state == "running" and not working and control.holder != "someone_else",
        error_code=row["error_code"] if state == "error" else None,
        message=message,
        last_screenshot_at=row["last_screenshot_at"],
    )


async def _publish(tenant: UUID, agent: UUID) -> None:
    await publish(tenant, TOPIC_TENANT, {"agent_id": str(agent)}, event="agent_computer")


async def _set(tenant: UUID, agent: UUID, **fields: Any) -> None:
    sets = ", ".join(f"{name} = ${i}" for i, name in enumerate(fields, start=3))
    await db.execute(
        f"UPDATE agent_computers SET {sets}, updated_at = now() WHERE tenant_id = $1 AND agent_id = $2",
        tenant,
        agent,
        *fields.values(),
    )


async def _bring_up(row: dict[str, Any], provider: ComputerProvider, *, reconnect: bool) -> None:
    error: str | None = None
    try:
        desktop: str = await provider.ensure_desktop(row["sandbox_id"])
    except ProviderError as exc:
        desktop, error = "error", exc.code
    if not reconnect and desktop == row["state"] == "booting":
        return
    await db.execute(
        """
        UPDATE agent_computers SET state = $4, error_code = $5,
            screen_generation = screen_generation + CASE WHEN $6 THEN 1 ELSE 0 END, updated_at = now()
        WHERE tenant_id = $1 AND agent_id = $2 AND screen_generation = $3
        """,
        row["tenant_id"],
        row["agent_id"],
        row["screen_generation"],
        desktop,
        error,
        error is None and (reconnect or row["state"] != "running"),
    )


async def _resume_queue(tenant: UUID, agent: UUID) -> None:
    from demarly.features.handoffs import service as handoffs  # late: handoffs reads this module

    await handoffs.kick_agent_queue(tenant, agent)


async def stop_screen(tenant: UUID, agent: UUID, *, observed: dict[str, Any] | None = None) -> bool:
    """Revoke the old session during a VM transition, or after a confirmed desktop stop.
    A VM change must invalidate even a stopped screen, since its first start may be in flight.
    After provider I/O only the observed version may be stopped. A newer session wins."""
    changed = await db.execute_count(
        """
        UPDATE agent_computers SET state = 'stopped', screen_generation = screen_generation + 1,
            control_holder = 'none', control_user_id = NULL, control_lease_id = NULL,
            control_expires_at = NULL, last_screenshot_at = NULL, error_code = NULL, updated_at = now()
        WHERE tenant_id = $1 AND agent_id = $2
          AND ($3::int IS NULL OR (screen_generation = $3 AND state = $4 AND updated_at = $5))
        """,
        tenant,
        agent,
        observed["screen_generation"] if observed else None,
        observed["state"] if observed else None,
        observed["updated_at"] if observed else None,
    )
    if changed and observed and observed["control_holder"] == "user" and observed["vm_state"] == "ready":
        await _resume_queue(tenant, agent)
    return bool(changed)


async def _settle(row: dict[str, Any], provider: ComputerProvider | None) -> dict[str, Any]:
    """Finish a requested start once the VM is ready, drop a screen whose VM went away, and drop a
    control lease left on a screen already marked stopped."""
    if provider is None:
        return row
    vm = row["vm_state"]
    if row["state"] == "booting" and vm == "ready":
        key = row["tenant_id"], row["agent_id"], row["screen_generation"]
        if key in _STARTING:
            return row
        _STARTING.add(key)
        try:
            await _bring_up(row, provider, reconnect=False)
        finally:
            _STARTING.discard(key)
    elif (row["state"] in ("running", "error") and vm in ("stopped", "stopping", "deleting", "deleted")) or (
        row["state"] == "stopped" and row["control_holder"] == "user"
    ):
        await stop_screen(row["tenant_id"], row["agent_id"], observed=row)
    else:
        return row
    return await _row(row["tenant_id"], row["agent_id"])


async def status(principal: Principal, agent: UUID) -> ComputerStatus:
    row = await _row(principal.tenant_id, agent)
    provider = _provider(row)
    row = await _settle(row, provider)
    return to_status(row, provider, principal)


async def start(principal: Principal, agent: UUID, *, reconnect: bool = False) -> ComputerStatus:
    tenant = principal.tenant_id
    row = await _row(tenant, agent)
    provider = _provider(row)
    if provider is None:
        raise Unavailable("The screen is not available with the current compute provider.", code="computer_unavailable")
    vm = row["vm_state"]
    if vm in ("failed", "deleting", "deleted"):
        raise Conflict("Fix or recreate this agent's computer first.", code="computer_vm_unavailable")
    if vm in ("stopped", "stopping", "provisioning", "starting"):
        if vm == "stopped":
            await managed.action(principal, agent, "start")
        await db.execute(
            "UPDATE agent_computers SET state='booting', error_code=NULL, updated_at=now() "
            "WHERE tenant_id=$1 AND agent_id=$2 AND state='stopped'",
            tenant,
            agent,
        )
    else:
        await _bring_up(row, provider, reconnect=reconnect)
    await log_activity(
        tenant,
        actor_type="user",
        actor_id=principal.user_id,
        action="agent_computer.reconnect" if reconnect else "agent_computer.start",
        entity_type="agent",
        entity_id=agent,
    )
    await _publish(tenant, agent)
    return await status(principal, agent)


def _require_running(row: dict[str, Any], provider: ComputerProvider | None) -> ComputerProvider:
    if provider is None:
        raise Unavailable("The screen is not available with the current compute provider.", code="computer_unavailable")
    if _derive(row, provider) != "running":
        raise _not_running()
    return provider


def _not_running() -> Conflict:
    return Conflict("The screen is not running. Start it first.", code="computer_not_running")


def _no_response() -> ApiError:
    return ApiError("The screen did not respond.", status_code=502, code="computer_provider_error")


async def _desktop_stopped(provider: ComputerProvider, row: dict[str, Any], exc: ProviderError) -> bool:
    """Whether a failed screenshot means the desktop is stopped. Only a definite answer counts:
    a failed or unclear state check leaves the screen (and any lease) as it is."""
    if exc.code == "desktop_not_running":
        return True
    if exc.code != "screenshot_failed":
        return False
    try:
        return await provider.desktop_state(row["sandbox_id"]) == "stopped"
    except ProviderError:
        return False


async def screenshot(principal: Principal, agent: UUID) -> tuple[str, bytes]:
    row = await _row(principal.tenant_id, agent)
    provider = _require_running(row, _provider(row))
    try:
        shot = await provider.screenshot(row["sandbox_id"])
    except ProviderError as exc:
        if await _desktop_stopped(provider, row, exc) and await stop_screen(row["tenant_id"], agent, observed=row):
            await _publish(row["tenant_id"], agent)
            raise _not_running() from exc
        raise _no_response() from exc
    await db.execute(
        "UPDATE agent_computers SET last_screenshot_at=now(), updated_at=now() "
        "WHERE tenant_id=$1 AND agent_id=$2 AND screen_generation=$3 AND state='running'",
        row["tenant_id"],
        agent,
        row["screen_generation"],
    )
    return shot.content_type, shot.data


def screen_path(token: str) -> str:
    """The live view, relative to the API base. The proxy serves Demarly's own page there for
    every provider, so the browser never needs a provider URL or the VM's noVNC UI."""
    return f"/computer-screen/{token}/"


async def live(principal: Principal, agent: UUID, policy: str) -> LiveView:
    row = await _row(principal.tenant_id, agent)
    provider = _require_running(row, _provider(row))
    lease: UUID | None = None
    if policy == "control":
        if not _control_live(row) or row["control_user_id"] != principal.user_id:
            raise Forbidden("Take control first.", code="computer_control_required")
        lease = row["control_lease_id"]
    try:
        await provider.live_target(row["sandbox_id"], policy)  # type: ignore[arg-type]
    except ProviderError as exc:
        raise _no_response() from exc
    cap = issue(principal.tenant_id, agent, policy, row["screen_generation"], lease)
    token = seal(cap)
    return LiveView(
        path=screen_path(token),
        policy=policy,  # type: ignore[arg-type]
        expires_at=datetime.fromtimestamp(cap.expires_at, UTC),
    )


async def take_control(principal: Principal, agent: UUID) -> ComputerStatus:
    tenant = principal.tenant_id
    async with db.transaction():
        row = await _row(tenant, agent, lock=True)
        _require_running(row, _provider(row))
        if _control_live(row) and row["control_user_id"] != principal.user_id:
            raise Conflict("Someone else is controlling this screen.", code="computer_controlled_by_other")
        if row["agent_status"] == "working" or await _run_reserved(tenant, agent):
            raise Conflict(
                f"{row['agent_name']} is working. Let its handoff finish or cancel it, then take control.",
                code="computer_agent_working",
            )
        renewing = _control_live(row)
        await _set(
            tenant,
            agent,
            control_holder="user",
            control_user_id=principal.user_id,
            control_lease_id=row["control_lease_id"] if renewing else uuid4(),
            control_expires_at=_now() + CONTROL_LEASE,
        )
    if not renewing:
        await log_activity(
            tenant,
            actor_type="user",
            actor_id=principal.user_id,
            action="agent_computer.take_control",
            entity_type="agent",
            entity_id=agent,
        )
        await _publish(tenant, agent)
    return await status(principal, agent)


async def _run_reserved(tenant: UUID, agent: UUID) -> bool:
    """A managed run was reserved or is open (claimed, not yet working, or still settling)."""
    return bool(
        await db.fetchval(
            "SELECT 1 FROM managed_agent_runs WHERE tenant_id = $1 AND agent_id = $2 AND finished_at IS NULL LIMIT 1",
            tenant,
            agent,
        )
    )


async def renew_control(principal: Principal, agent: UUID, lease_id: UUID) -> ComputerStatus:
    """Extend the caller's own live lease, only while the screen runs. Refusal never clears it."""
    tenant = principal.tenant_id
    async with db.transaction():
        row = await _row(tenant, agent, lock=True)
        held = (
            _control_live(row) and row["control_lease_id"] == lease_id and row["control_user_id"] == principal.user_id
        )
        if not held or _derive(row, _provider(row)) != "running":
            raise Conflict("Your control of this screen ended. Take control again.", code="computer_control_ended")
        await _set(tenant, agent, control_expires_at=_now() + CONTROL_LEASE)
    return await status(principal, agent)


async def hand_back(principal: Principal, agent: UUID) -> ComputerStatus:
    tenant = principal.tenant_id
    async with db.transaction():
        row = await _row(tenant, agent, lock=True)
        if _control_live(row) and row["control_user_id"] != principal.user_id:
            raise Conflict("Someone else is controlling this screen.", code="computer_controlled_by_other")
        held = row["control_holder"] == "user"
        if held:
            await _set(
                tenant,
                agent,
                control_holder="none",
                control_user_id=None,
                control_lease_id=None,
                control_expires_at=None,
            )
    if held:
        await log_activity(
            tenant,
            actor_type="user",
            actor_id=principal.user_id,
            action="agent_computer.hand_back",
            entity_type="agent",
            entity_id=agent,
        )
        await _publish(tenant, agent)
        await _resume_queue(tenant, agent)
    return await status(principal, agent)


async def user_holds_control(tenant: UUID, agent: UUID) -> bool:
    """True while a person holds an unexpired control lease on this agent's screen."""
    return bool(
        await db.fetchval(
            """
            SELECT 1 FROM agent_computers WHERE tenant_id = $1 AND agent_id = $2
              AND control_holder = 'user' AND control_expires_at > now()
            """,
            tenant,
            agent,
        )
    )


async def lock_user_control(tenant: UUID, agent: UUID) -> bool:
    """`user_holds_control`, for a caller inside a transaction that is about to start a run.

    Locks the computer row (creating it first, like `take_control`) until the caller commits, so a
    concurrent `take_control` waits and then sees the run this transaction reserved.
    """
    await db.execute(
        """
        INSERT INTO agent_computers (tenant_id, agent_id)
        SELECT tenant_id, agent_id FROM managed_agents WHERE tenant_id = $1 AND agent_id = $2
        ON CONFLICT DO NOTHING
        """,
        tenant,
        agent,
    )
    row = await db.fetchrow(
        """
        SELECT control_holder, control_expires_at FROM agent_computers
        WHERE tenant_id = $1 AND agent_id = $2 FOR UPDATE
        """,
        tenant,
        agent,
    )
    return row is not None and _control_live(dict(row))


# --------------------------------------------------------------------------------------------
# Screen proxy authority
# --------------------------------------------------------------------------------------------


class ScreenSession:
    """What a verified capability grants: one agent's screen, view or control."""

    def __init__(self, cap: ScreenCapability, row: dict[str, Any], provider: ComputerProvider) -> None:
        self.cap = cap
        self.row = row
        self.provider = provider

    @property
    def sandbox_id(self) -> str:
        return self.row["sandbox_id"]

    @property
    def interactive(self) -> bool:
        return self.cap.policy == "control"


async def authorize_screen(cap: ScreenCapability | None, *, opening: bool) -> ScreenSession | None:
    """The proxy's check. `opening` also enforces the capability's expiry; an open connection
    keeps working past it while the generation and the control lease still match."""
    if cap is None or (opening and cap.expires_at < time.time()):
        return None
    row = await db.fetchrow(_ROW_SQL, cap.tenant_id, cap.agent_id)
    if row is None:
        return None
    row = dict(row)
    provider = _provider(row)
    if provider is None or row["screen_generation"] != cap.generation or _derive(row, provider) != "running":
        return None
    if cap.policy == "control" and (
        not _control_live(row) or row["control_lease_id"] != cap.lease_id or row["control_user_id"] is None
    ):
        return None
    return ScreenSession(cap, row, provider)
