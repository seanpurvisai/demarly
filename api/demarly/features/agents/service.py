"""Tenant-scoped agent roster and reporting relationships."""

import os
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import get_args
from uuid import UUID

from asyncpg import UniqueViolationError

from demarly import db, secrets
from demarly.activity import log_activities, log_activity
from demarly.adapters import base
from demarly.auth import Principal
from demarly.config import get_settings
from demarly.core import links
from demarly.errors import BadRequest, Conflict, NotFound
from demarly.events import TOPIC_TENANT, publish
from demarly.ids import new_public_id

from .schemas import (
    TERMINAL_PRODUCTS,
    AdapterInfo,
    Agent,
    AgentCard,
    AgentCreate,
    AgentPatch,
    AgentStatus,
    AgentTestResult,
    OrgNode,
    Position,
    Product,
    TestCheck,
)

_AGENT_ORDER = "ORDER BY a.is_orchestrator DESC, lower(a.name), a.id"
_AGENT_VIEW = """
    SELECT a.*, l.kind AS link_kind, l.status AS link_status, l.wake AS link_wake,
           c.delivery_mode,
           COALESCE(c.product = 'grok_bot' AND c.registered_at IS NOT NULL
                    AND c.delivery_mode = 'checks_when_asked' AND l.status IN ('active', 'pending')
                    AND 'handoffs:work' = ANY(l.scopes), false) AS can_set_up_automatic_checking,
           CASE WHEN m.agent_id IS NOT NULL THEN jsonb_build_object(
               'state',m.state,'model_id',m.model_id,'color',m.color,'provider',m.provider,
               'operation_id',m.operation_id,'error_code',m.error_code) END AS managed,
           EXISTS (SELECT 1 FROM vps_devices v
                   WHERE v.tenant_id = a.tenant_id AND v.link_id = a.link_id) AS on_vps,
           ARRAY(SELECT substr(s.name, length(p.secret_prefix) + 1) FROM secrets s
                 WHERE s.tenant_id = a.tenant_id AND starts_with(s.name, p.secret_prefix)
                 ORDER BY s.name) AS secret_names
    FROM agents a
    LEFT JOIN managed_agents m ON m.tenant_id=a.tenant_id AND m.agent_id=a.id
    LEFT JOIN agent_links l ON l.tenant_id = a.tenant_id AND l.id = a.link_id
    LEFT JOIN connect_attempts c ON c.tenant_id = a.tenant_id AND c.link_id = a.link_id
         AND c.agent_id = a.id AND (c.phase = 'connected' OR
             (c.phase = 'testing_wake' AND c.product = 'grok_bot' AND c.delivery_mode = 'checks_on_schedule'))
    CROSS JOIN LATERAL (SELECT 'agent/' || a.id::text || '/' AS secret_prefix) p
    WHERE a.tenant_id = $1 AND a.archived_at IS NULL
"""


async def lock_roster(tenant_id: UUID) -> None:
    # The same lock covers link revocations and changes to the reporting graph.
    await db.advisory_xact_lock(f"agents.roster:{tenant_id}")


@asynccontextmanager
async def roster_transaction(tenant_id: UUID) -> AsyncIterator[None]:
    """Serialize roster changes with link revocations until this transaction commits."""
    async with db.transaction():
        await lock_roster(tenant_id)
        yield


async def ensure_orchestrator(tenant_id: UUID) -> dict:
    query = "SELECT * FROM agents WHERE tenant_id = $1 AND is_orchestrator"
    row = await db.fetchrow(query, tenant_id)
    if row is not None:
        return row
    async with roster_transaction(tenant_id):
        row = await db.fetchrow(query, tenant_id)
        if row is not None:
            return row
        name = getattr(get_settings(), "orchestrator_name", None) or os.getenv("ORCHESTRATOR_NAME", "Demarly")
        row = await db.fetchrow(
            """
            INSERT INTO agents (tenant_id, public_id, name, title, status, is_orchestrator)
            VALUES ($1, $2, $3, 'Orchestrator', 'ready', true) RETURNING *
            """,
            tenant_id,
            new_public_id("agt"),
            name.strip() or "Demarly",
        )
        assert row is not None
        await log_activity(
            tenant_id, actor_type="system", action="agent.created", entity_type="agent", entity_id=row["id"]
        )
    return row


async def get_agent(tenant_id: UUID, agent_id: UUID) -> dict | None:
    return await db.fetchrow(
        "SELECT * FROM agents WHERE tenant_id = $1 AND id = $2 AND archived_at IS NULL", tenant_id, agent_id
    )


async def agents_for_link(tenant_id: UUID, link_id: UUID) -> list[dict]:
    return await db.fetch(
        f"SELECT a.* FROM agents a WHERE tenant_id = $1 AND link_id = $2 {_AGENT_ORDER}", tenant_id, link_id
    )


def _card_fields(row: dict) -> dict:
    adapter_type = row["adapter_type"]
    if row.get("on_vps"):
        where = "your_machine"
    elif row["is_orchestrator"] or adapter_type == "bridge" or row["link_kind"] == "bridge":
        where = "local_harness"
    elif adapter_type == "mailbox" and str(row["adapter_config"].get("product")) in TERMINAL_PRODUCTS:
        where = "terminal"
    elif adapter_type in {"runs_http", "openclaw_gateway"} or row["link_kind"] in {"hermes", "openclaw"}:
        where = "your_machine"
    else:
        where = "cloud"
    capabilities = base.adapter_capabilities(adapter_type)
    return {**row, "where": where, "adapter_capabilities": capabilities.to_dict() if capabilities else None}


async def _roster(tenant_id: UUID) -> list[dict]:
    query = f"{_AGENT_VIEW} {_AGENT_ORDER}"
    rows = await db.fetch(query, tenant_id)
    # The orchestrator sorts first. Only new workspaces need the provisioning lock.
    if not rows or not rows[0]["is_orchestrator"]:
        await ensure_orchestrator(tenant_id)
        return await db.fetch(query, tenant_id)
    return rows


async def list_agent_cards(tenant_id: UUID) -> list[AgentCard]:
    return [AgentCard.model_validate(_card_fields(row)) for row in await _roster(tenant_id)]


def _secret_keys(adapter_type: str) -> set[str]:
    adapter = base.registered_adapters().get(adapter_type)
    if adapter is None:
        return set()
    return {field.key for field in adapter.config_schema() if field.secret or field.type == "secret"}


def _agent_view(row: dict) -> Agent:
    hidden_keys = _secret_keys(row["adapter_type"]) | set(row["secret_names"])
    config = {key: value for key, value in row["adapter_config"].items() if key not in hidden_keys}
    kind = row["link_kind"]
    default_product = {"grok": "grok_bot", "bridge": "custom"}.get(kind, kind or "custom")
    product = config.get("product") or default_product
    if product not in get_args(Product.__value__):
        product = "custom"
    delivery = row["delivery_mode"]
    if delivery in (None, "unverified"):
        delivery = None
        if row["adapter_type"] == "mailbox" and row["link_status"] == "active":
            from demarly.adapters.mailbox import doorbell_wake, wake_url

            if doorbell_wake(row):
                delivery = "wakes_via_browser"
            elif wake_url({"wake": row["link_wake"]}):
                delivery = "wakes_on_handoff"
            else:
                delivery = "checks_when_asked"
    return Agent.model_validate(
        {
            **_card_fields(row),
            "product": "demarly" if row["is_orchestrator"] else product,
            "adapter_config": config,
            "delivery_mode": delivery,
        }
    )


async def list_agents(tenant_id: UUID) -> list[Agent]:
    return [_agent_view(row) for row in await _roster(tenant_id)]


async def agent_view(tenant_id: UUID, agent_id: UUID) -> Agent:
    row = await db.fetchrow(f"{_AGENT_VIEW} AND a.id = $2", tenant_id, agent_id)
    if row is None:
        raise NotFound("Agent not found.")
    return _agent_view(row)


async def organisation(tenant_id: UUID) -> list[OrgNode]:
    nodes = {agent.id: OrgNode(**agent.model_dump(), reports=[]) for agent in await list_agents(tenant_id)}
    roots = []
    for node in nodes.values():
        parent = nodes.get(node.reports_to) if node.reports_to is not None else None
        if parent is None or node.is_orchestrator:
            roots.append(node)
        else:
            parent.reports.append(node)
    return roots


def _validate_config(adapter_type: str, config: dict, secret_names: set[str]) -> None:
    if config.keys() & (_secret_keys(adapter_type) | secret_names):
        raise BadRequest("Send adapter credentials in the secrets field.", code="secret_in_config")


async def _save_secrets(tenant_id: UUID, agent_id: UUID, values: dict[str, str | None]) -> None:
    for key, value in values.items():
        if not key.strip() or "\x00" in key:
            raise BadRequest("Adapter secrets need a valid name.")
        name = f"agent/{agent_id}/{key}"
        if value is None:
            await secrets.delete_secret(tenant_id, name)
        else:
            await secrets.put_secret(tenant_id, name, value)


async def _check_link(tenant_id: UUID, link_id: UUID | None) -> None:
    if link_id is None:
        return
    link = await links.get_link(tenant_id, link_id)
    if link is None:
        raise NotFound("Link not found.")
    if link["status"] == "revoked":
        raise Conflict("This link is revoked.", code="link_revoked")


async def _check_parent(tenant_id: UUID, parent_id: UUID | None, agent_id: UUID, *, root: bool = False) -> None:
    if parent_id is None:
        return
    if parent_id == agent_id:
        raise Conflict("An agent cannot report to itself.", code="reporting_cycle")
    ancestors = await db.fetch(
        """
        WITH RECURSIVE chain AS (
            SELECT id, reports_to FROM agents WHERE tenant_id = $1 AND id = $2 AND archived_at IS NULL
            UNION
            SELECT a.id, a.reports_to FROM agents a JOIN chain c ON a.id = c.reports_to
            WHERE a.tenant_id = $1
        )
        SELECT id FROM chain
        """,
        tenant_id,
        parent_id,
    )
    if not ancestors:
        raise NotFound("Reporting manager not found.")
    if any(row["id"] == agent_id for row in ancestors):
        raise Conflict("That reporting relationship would create a cycle.", code="reporting_cycle")
    if root:
        raise Conflict("The orchestrator must remain a root.", code="orchestrator_protected")


async def _publish_agent(tenant_id: UUID, agent: Agent) -> None:
    await publish(tenant_id, TOPIC_TENANT, {"agent": agent.model_dump(mode="json")}, event="agent")


async def _audit(principal: Principal, action: str, *entity_ids: UUID, link_id: UUID | None = None) -> None:
    await log_activities(
        principal.tenant_id,
        entity_ids,
        actor_type="user",
        actor_id=principal.user_id,
        action=action,
        # The managed_agent actions refer to the same agent records as the roster.
        entity_type="agent" if action.startswith("managed_agent.") else action.partition(".")[0],
        details={"link_id": str(link_id)} if link_id else None,
    )


async def create_agent(principal: Principal, body: AgentCreate) -> Agent:
    tenant_id = principal.tenant_id
    if body.adapter_type == "boat_managed":
        raise Conflict("Use managed agent setup.")
    config = dict(body.adapter_config)
    if body.product is not None:
        config["product"] = body.product
    _validate_config(body.adapter_type, config, set(body.secrets))
    async with roster_transaction(tenant_id):
        orchestrator = await ensure_orchestrator(tenant_id)
        parent_id = body.reports_to if "reports_to" in body.model_fields_set else orchestrator["id"]
        await _check_link(tenant_id, body.link_id)
        if parent_id is not None and await get_agent(tenant_id, parent_id) is None:
            raise NotFound("Reporting manager not found.")
        try:
            agent_id = await db.fetchval(
                """
                INSERT INTO agents (tenant_id, public_id, name, title, capabilities, link_id,
                                    adapter_type, adapter_config, reports_to)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9) RETURNING id
                """,
                tenant_id,
                new_public_id("agt"),
                body.name,
                body.title,
                body.capabilities,
                body.link_id,
                body.adapter_type,
                config,
                parent_id,
            )
        except UniqueViolationError as exc:
            if exc.constraint_name != "agents_tenant_name_key":
                raise
            raise Conflict("An agent with that name already exists.", code="agent_name_taken") from exc
        await _save_secrets(tenant_id, agent_id, body.secrets)
        agent = await agent_view(tenant_id, agent_id)
        await _audit(principal, "agent.created", agent_id)
        await _publish_agent(tenant_id, agent)
    return agent


async def update_agent(principal: Principal, agent_id: UUID, body: AgentPatch) -> Agent:
    tenant_id = principal.tenant_id
    fields = body.model_fields_set
    async with roster_transaction(tenant_id):
        current = await agent_view(tenant_id, agent_id)
        if body.adapter_type == "boat_managed" or (
            current.managed and fields & {"link_id", "adapter_type", "adapter_config", "product", "secrets"}
        ):
            raise Conflict("Use managed agent settings.")
        if "reports_to" in fields:
            await _check_parent(tenant_id, body.reports_to, agent_id, root=current.is_orchestrator)
        if "link_id" in fields:
            await _check_link(tenant_id, body.link_id)
        config = body.adapter_config
        if config is not None and "product" not in config and "product" in current.adapter_config:
            config = {**config, "product": current.adapter_config["product"]}
        if "product" in fields:
            config = dict(current.adapter_config if config is None else config)
            if body.product is None:
                config.pop("product", None)
            else:
                config["product"] = body.product
        if config is not None or body.adapter_type is not None or body.secrets:
            config = current.adapter_config if config is None else config
            _validate_config(
                body.adapter_type or current.adapter_type, config, set(current.secret_names) | set(body.secrets)
            )
        try:
            await db.execute(
                """
                UPDATE agents SET name = coalesce($3, name), title = coalesce($4, title),
                    capabilities = coalesce($5, capabilities),
                    link_id = CASE WHEN $6 THEN $7 ELSE link_id END,
                    adapter_type = coalesce($8, adapter_type), adapter_config = coalesce($9, adapter_config),
                    reports_to = CASE WHEN $10 THEN $11 ELSE reports_to END
                WHERE tenant_id = $1 AND id = $2
                """,
                tenant_id,
                agent_id,
                body.name,
                body.title,
                body.capabilities,
                "link_id" in fields,
                body.link_id,
                body.adapter_type,
                config,
                "reports_to" in fields,
                body.reports_to,
            )
        except UniqueViolationError as exc:
            if exc.constraint_name != "agents_tenant_name_key":
                raise
            raise Conflict("An agent with that name already exists.", code="agent_name_taken") from exc
        await _save_secrets(tenant_id, agent_id, body.secrets)
        agent = await agent_view(tenant_id, agent_id)
        await _audit(principal, "agent.updated", agent_id)
        await _publish_agent(tenant_id, agent)
    return agent


async def delete_agent(principal: Principal, agent_id: UUID) -> None:
    tenant_id = principal.tenant_id
    async with roster_transaction(tenant_id):
        current = await agent_view(tenant_id, agent_id)
        if current.managed:
            raise Conflict("Use managed agent deletion.")
        if current.is_orchestrator:
            raise Conflict("The orchestrator cannot be deleted.", code="orchestrator_protected")
        await db.execute("DELETE FROM agents WHERE tenant_id = $1 AND id = $2", tenant_id, agent_id)
        await secrets.delete_secrets(tenant_id, f"agent/{agent_id}/")
        await _audit(principal, "agent.deleted", agent_id)


async def _write_status(tenant_id: UUID, agent_id: UUID, status: str, *, resume: bool = False) -> Agent:
    await db.execute(
        """
        UPDATE agents
        SET status = $3, paused_at = CASE WHEN $3 = 'paused' THEN coalesce(paused_at, now()) END
        WHERE tenant_id = $1 AND id = $2 AND (NOT $4 OR status = 'paused')
        """,
        tenant_id,
        agent_id,
        status,
        resume,
    )
    agent = await agent_view(tenant_id, agent_id)
    await _publish_agent(tenant_id, agent)
    return agent


async def set_agent_status(tenant_id: UUID, agent_id: UUID, status: str) -> None:
    if status not in get_args(AgentStatus.__value__):
        raise BadRequest("Unknown agent status.")
    async with db.transaction():
        await _write_status(tenant_id, agent_id, status)


async def set_paused(principal: Principal, agent_id: UUID, *, paused: bool) -> Agent:
    async with db.transaction():
        if (await agent_view(principal.tenant_id, agent_id)).managed:
            raise Conflict("Use managed runtime controls.")
        agent = await _write_status(principal.tenant_id, agent_id, "paused" if paused else "ready", resume=not paused)
        await _audit(principal, "agent.updated", agent_id)
    return agent


async def save_positions(principal: Principal, positions: dict[UUID, Position | None]) -> None:
    if not positions:
        return
    tenant_id = principal.tenant_id
    async with roster_transaction(tenant_id):
        changed = await db.execute_count(
            """
            UPDATE agents a SET position = p.coords
            FROM jsonb_to_recordset($2) AS p(agent_id uuid, coords jsonb)
            WHERE a.tenant_id = $1 AND a.id = p.agent_id
            """,
            tenant_id,
            [{"agent_id": key, "coords": value} for key, value in positions.items()],
        )
        if changed != len(positions):
            raise NotFound("Agent not found.")
        await _audit(principal, "agent.updated", *positions)


async def clear_positions(principal: Principal) -> None:
    tenant_id = principal.tenant_id
    async with roster_transaction(tenant_id):
        changed = await db.fetch(
            "UPDATE agents SET position = NULL WHERE tenant_id = $1 AND position IS NOT NULL RETURNING id",
            tenant_id,
        )
        await _audit(principal, "agent.updated", *(row["id"] for row in changed))


def list_adapters() -> list[AdapterInfo]:
    registered = base.registered_adapters()
    result = []
    for adapter_type in base.ADAPTER_TYPES:
        if adapter_type == "boat_managed":
            continue
        adapter = registered.get(adapter_type)
        fields = []
        if adapter is not None:
            for field in adapter.config_schema():
                field_type = (
                    "secret" if field.secret else {"textarea": "text", "toggle": "boolean"}.get(field.type, field.type)
                )
                data = {"key": field.key, "label": field.label, "type": field_type, "required": field.required}
                if field.hint:
                    data["hint"] = field.hint
                if field.options:
                    data["options"] = [{"value": option.value, "label": option.label} for option in field.options]
                if field.default is not None and field_type != "secret":
                    data["default"] = field.default
                fields.append(data)
        result.append(
            AdapterInfo.model_validate(
                {
                    "type": adapter_type,
                    "installed": adapter is not None,
                    "config_schema": fields,
                    "capabilities": adapter.capabilities.to_dict() if adapter else None,
                }
            )
        )
    return result


async def test_adapter(tenant_id: UUID, agent_id: UUID) -> AgentTestResult:
    agent = await get_agent(tenant_id, agent_id)
    if agent is None:
        raise NotFound("Agent not found.")
    try:
        if agent["adapter_type"] == "boat_managed":
            raise Conflict("Use managed runtime controls.")
        adapter = base.get_adapter(agent["adapter_type"])
    except base.UnknownAdapterError:
        raise Conflict("This adapter is not installed.", code="adapter_not_installed") from None
    credentials = await secrets.get_secrets(tenant_id, f"agent/{agent_id}/")
    link = await links.get_link(tenant_id, agent["link_id"]) if agent["link_id"] else None
    hidden_keys = credentials.keys() | _secret_keys(adapter.type)
    config = {key: val for key, val in agent["adapter_config"].items() if key not in hidden_keys}
    ctx = base.AdapterTestContext(
        tenant_id=tenant_id, config=config, secrets=credentials, agent={**agent, "adapter_config": config}, link=link
    )
    try:
        result = await adapter.test(ctx)
    except Exception:
        return AgentTestResult(ok=False, checks=[TestCheck(name="Connection", ok=False, detail="Adapter test failed.")])
    values = set(credentials.values())
    if link and link["wake"].get("url"):
        wake_key = await secrets.get_secret(tenant_id, f"link/{link['id']}/wake_key")
        if wake_key:
            values.add(wake_key)
    values.discard("")
    alternatives = "|".join(re.escape(value) for value in sorted(values, key=len, reverse=True))
    pattern = re.compile(alternatives) if alternatives else None
    checks = [
        TestCheck(
            name=pattern.sub("[redacted]", check.name) if pattern else check.name,
            ok=check.ok,
            detail=pattern.sub("[redacted]", check.message) if pattern else check.message,
        )
        for check in result.checks
    ]
    if result.ok and adapter.type == "runs_http":
        async with db.transaction():
            changed = await db.execute_count(
                """
                UPDATE agents SET status = 'ready'
                WHERE tenant_id = $1 AND id = $2 AND status = 'offline' AND adapter_type = 'runs_http'
                """,
                tenant_id,
                agent_id,
            )
            if changed:
                await _publish_agent(tenant_id, await agent_view(tenant_id, agent_id))
    return AgentTestResult(ok=result.ok, checks=checks)
