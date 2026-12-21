from typing import get_args
from uuid import UUID, uuid4

from asyncpg import UniqueViolationError

from demarly import db
from demarly.auth import Principal
from demarly.errors import ApiError, BadRequest, Conflict, NotFound, Unavailable
from demarly.events import TOPIC_TENANT, publish
from demarly.features.agents import service as roster
from demarly.ids import new_public_id
from demarly.jobs import enqueue

from .openrouter_catalog import UNAVAILABLE_CATALOGUE, ModelCatalogue, openrouter_catalogue
from .provider import configured_boat_size, configured_provider_name, openrouter_key
from .schemas import Accepted, Color, Create, Operation, Patch, Provider

KIND = "managed_agents.lifecycle"
CAPACITY = 5
TRANSITION = {
    "create": "provisioning",
    "start": "starting",
    "restart": "starting",
    "stop": "stopping",
    "delete": "deleting",
}


# 730 hours of VM usage at the pilot rates documented in MANAGED-BOAT-AGENTS.md section 7.
_MONTHLY_ESTIMATE = {"small": 13.14, "default": 26.28}


async def catalogue(provider: Provider | None) -> ModelCatalogue:
    if provider == "fake":
        return ModelCatalogue({"demo-grok": "Demo Grok", "demo-claude": "Demo Claude"})
    if provider == "boat":
        try:
            key = openrouter_key()
        except ValueError:
            return UNAVAILABLE_CATALOGUE
        return await openrouter_catalogue.get(key)
    return ModelCatalogue({})


async def options() -> dict:
    provider = configured_provider_name()
    model_catalogue = await catalogue(provider)
    size = configured_boat_size() if provider == "boat" else "local" if provider == "fake" else None
    return {
        "enabled": bool(model_catalogue.models),
        "model_catalogue_unavailable": model_catalogue.unavailable,
        "provider": provider,
        "size": size,
        "estimate_monthly_usd": 0 if provider == "fake" else _MONTHLY_ESTIMATE.get(size),
        "models": [{"id": key, "label": label} for key, label in model_catalogue.models.items()],
        "colors": [{"id": key, "label": key.capitalize()} for key in get_args(Color.__value__)],
    }


def require_provider(bound: Provider | None = None) -> Provider:
    selected = configured_provider_name()
    if selected is None:
        raise Unavailable("Managed agent setup is unavailable.")
    if bound is not None and selected != bound:
        raise Conflict(
            "Switch to this agent's compute provider to manage its runtime.", code="managed_provider_mismatch"
        )
    return selected


def require_model(model_catalogue: ModelCatalogue, model: str) -> None:
    if model_catalogue.unavailable:
        raise Unavailable("OpenRouter models are temporarily unavailable.", code="managed_model_catalogue_unavailable")
    if model not in model_catalogue.models:
        raise BadRequest("Choose a model available for this workspace.", code="managed_model_unavailable")


async def operation(tenant: UUID, op: UUID) -> Operation:
    row = await db.fetchrow(
        "SELECT *, id AS operation_id FROM managed_agent_operations WHERE tenant_id=$1 AND id=$2", tenant, op
    )
    if row is None:
        raise NotFound("Managed operation not found.")
    return Operation.model_validate(row)


async def publish_state(tenant: UUID, agent: UUID, state: str) -> None:
    if state == "deleted":
        await publish(tenant, TOPIC_TENANT, {"agent_id": str(agent), "state": state}, event="agent")
    else:
        await roster._publish_agent(tenant, await roster.agent_view(tenant, agent))


async def queue(principal: Principal, agent: UUID, op: UUID, action: str, key=None, data=None) -> Accepted:
    tenant = principal.tenant_id
    await db.execute(
        """
        INSERT INTO managed_agent_operations(tenant_id,agent_id,id,action,request_key,request_data)
        VALUES ($1,$2,$3,$4,$5,$6)
    """,
        tenant,
        agent,
        op,
        action,
        key,
        data,
    )
    await db.execute(
        """
        UPDATE managed_agents SET state=$3,operation_id=$4,error_code=NULL WHERE tenant_id=$1 AND agent_id=$2
    """,
        tenant,
        agent,
        TRANSITION[action],
        op,
    )
    await db.execute("UPDATE agents SET status='offline' WHERE tenant_id=$1 AND id=$2", tenant, agent)
    if action != "create":
        # Revoke control in the same transaction even if nobody polls the screen during a restart.
        from demarly.features.agent_computer.service import stop_screen

        await stop_screen(tenant, agent)
    await enqueue(KIND, {"operation_id": str(op)}, tenant_id=tenant, dedupe_key=str(op))
    await roster._audit(principal, "managed_agent." + action, agent)
    await publish_state(tenant, agent, TRANSITION[action])
    return Accepted(agent_id=agent, operation_id=op)


async def _replay_create(tenant: UUID, key: str, request_data: dict) -> Accepted | None:
    previous = await db.fetchrow(
        "SELECT agent_id,id,request_data FROM managed_agent_operations WHERE tenant_id=$1 AND request_key=$2",
        tenant,
        key,
    )
    if previous is None:
        return None
    if previous["request_data"] != request_data:
        raise Conflict("That request key was used for different settings.")
    return Accepted(agent_id=previous["agent_id"], operation_id=previous["id"])


async def create(principal: Principal, body: Create, key: str) -> Accepted:
    tenant = principal.tenant_id
    request_data = body.model_dump()
    if replay := await _replay_create(tenant, key, request_data):
        return replay

    provider = None
    validation_error = None
    try:
        provider = require_provider()
        require_model(await catalogue(provider), body.model_id)
    except ApiError as exc:
        validation_error = exc

    async with db.transaction():
        await roster.lock_roster(tenant)
        # Another caller may have accepted this same request during the remote lookup.
        if replay := await _replay_create(tenant, key, request_data):
            return replay
        if validation_error is not None:
            raise validation_error
        count = await db.fetchval("SELECT count(*) FROM managed_agents WHERE tenant_id=$1 AND state!='deleted'", tenant)
        if count >= CAPACITY:
            raise ApiError("Workspace managed agent capacity reached.", status_code=429, code="managed_agent_quota")
        parent = await roster.ensure_orchestrator(tenant)
        try:
            agent = await db.fetchval(
                """
                INSERT INTO agents(tenant_id, public_id,name,reports_to,adapter_type)
                VALUES ($1,$2,$3,$4,'boat_managed') RETURNING id
            """,
                tenant,
                new_public_id("agt"),
                body.name,
                parent["id"],
            )
        except UniqueViolationError as exc:
            if exc.constraint_name != "agents_tenant_name_key":
                raise
            raise Conflict("An agent with that name already exists.", code="agent_name_taken") from exc
        op = uuid4()
        await db.execute(
            """
            INSERT INTO managed_agents(tenant_id,agent_id,operation_id,model_id,color,state,provider)
            VALUES ($1,$2,$3,$4,$5,'provisioning',$6)
        """,
            tenant,
            agent,
            op,
            body.model_id,
            body.color,
            provider,
        )
        return await queue(principal, agent, op, "create", key, request_data)


async def locked(tenant: UUID, agent: UUID) -> dict:
    row = await db.fetchrow(
        """
        SELECT * FROM managed_agents WHERE tenant_id=$1 AND agent_id=$2 AND state!='deleted' FOR UPDATE
    """,
        tenant,
        agent,
    )
    if row is None:
        raise NotFound("Managed agent not found.")
    return row


async def patch(principal: Principal, agent: UUID, body: Patch):
    tenant = principal.tenant_id
    if not body.model_fields_set or any(getattr(body, f) is None for f in body.model_fields_set):
        raise BadRequest("Provide a name, model or color.")
    model_catalogue = None
    while True:
        async with db.transaction():
            await roster.lock_roster(tenant)
            row = await locked(tenant, agent)
            if row["state"] == "deleting":
                raise Conflict("This agent is being deleted.")
            if body.model_id is None or body.model_id == row["model_id"]:
                return await _patch_fields(principal, agent, body)
            provider = require_provider(row["provider"])
            if model_catalogue is not None:
                require_model(model_catalogue, body.model_id)
                return await _patch_fields(principal, agent, body)

        # A model change may need OpenRouter. Release the locks for that lookup,
        # then recheck the tenant's current record before writing.
        model_catalogue = await catalogue(provider)


async def _patch_fields(principal: Principal, agent: UUID, body: Patch):
    tenant = principal.tenant_id
    if body.name is not None:
        try:
            await db.execute("UPDATE agents SET name=$3 WHERE tenant_id=$1 AND id=$2", tenant, agent, body.name)
        except UniqueViolationError as exc:
            raise Conflict("An agent with that name already exists.", code="agent_name_taken") from exc
    await db.execute(
        """
        UPDATE managed_agents SET model_id=coalesce($3,model_id), color=coalesce($4,color),
            config_revision=config_revision+CASE WHEN $3 IS NOT NULL AND model_id<>$3 THEN 1 ELSE 0 END
        WHERE tenant_id=$1 AND agent_id=$2
    """,
        tenant,
        agent,
        body.model_id,
        body.color,
    )
    await roster._audit(principal, "managed_agent.updated", agent)
    result = await roster.agent_view(tenant, agent)
    await roster._publish_agent(tenant, result)
    return result


async def action(principal: Principal, agent: UUID, requested: str) -> Accepted:
    tenant = principal.tenant_id
    async with db.transaction():
        await roster.lock_roster(tenant)
        row = await locked(tenant, agent)
        require_provider(row["provider"])
        last = await operation(tenant, row["operation_id"])
        if last.state == "pending" and requested == last.action:
            return Accepted(agent_id=agent, operation_id=last.operation_id)
        if requested == "retry":
            if last.state != "failed" or not last.retryable:
                raise Conflict("This operation cannot be retried.")
            requested = last.action
        elif row["state"] not in {
            "stop": {"ready"},
            "restart": {"ready"},
            "start": {"stopped"},
            "delete": {"ready", "failed", "stopped"},
        }.get(requested, set()):
            raise Conflict("This action is unavailable in the current state.")
        if requested in {"stop", "restart", "delete"} and await db.fetchval(
            """
            SELECT EXISTS(SELECT FROM handoffs WHERE tenant_id=$1 AND agent_id=$2
                AND state NOT IN ('done','failed','cancelled','expired'))
                OR EXISTS(SELECT FROM managed_agent_runs WHERE tenant_id=$1 AND agent_id=$2 AND finished_at IS NULL)
        """,
            tenant,
            agent,
        ):
            raise Conflict("Finish or cancel the active handoff first.", code="agent_busy")
        return await queue(principal, agent, uuid4(), requested)
