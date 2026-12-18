import asyncio
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from demarly import db
from demarly.features.agents.service import lock_roster
from demarly.jobs import Job, JobFailed, JobRetry, job_handler, recurring

from .boat import BoatProvider
from .provider import (
    FAKE_RUNTIME_VERSION,
    RUNTIME_PROTOCOL,
    ManagedProvider,
    ProviderError,
    configured_provider_name,
    get_provider,
)
from .service import KIND, publish_state

logger = logging.getLogger(__name__)


async def wait_status(provider: ManagedProvider, sandbox: str, target: str) -> None:
    live = isinstance(provider, BoatProvider)
    for _ in range(150 if live else 12):
        current = await provider.status(sandbox)
        if current == target:
            return
        if current == "missing":
            raise ProviderError("sandbox_missing")
        await asyncio.sleep(2 if live else 0.1)
    raise ProviderError("sandbox_transition_timeout", retryable=True)


async def run_operation(tenant: UUID, row: dict) -> str:
    if configured_provider_name() != row["provider"]:
        raise ProviderError("provider_unavailable", retryable=True)
    provider = get_provider(tenant)
    if provider is None:
        raise ProviderError("provider_unavailable", retryable=True)
    agent, op, action = row["agent_id"], row["operation_id"], row["action"]
    sandbox = row["sandbox_id"]
    if sandbox is None:
        if isinstance(provider, BoatProvider):
            requested = row["boat_create_requested_at"]
            if requested is not None and datetime.now(UTC) - requested >= timedelta(hours=23):
                raise ProviderError("boat_create_needs_reconciliation")
            if action == "delete" and requested is None:
                return "deleted"
            if requested is None:
                await db.execute(
                    """
                    UPDATE managed_agents SET boat_create_requested_at = coalesce(boat_create_requested_at, now())
                    WHERE tenant_id=$1 AND agent_id=$2 AND operation_id=$3
                    """,
                    tenant,
                    agent,
                    op,
                )
            try:
                sandbox = await provider.create(request_key=str(agent), agent_id=agent)
            except ProviderError as exc:
                if requested is None and not exc.ambiguous:
                    await db.execute(
                        """
                        UPDATE managed_agents SET boat_create_requested_at=NULL
                        WHERE tenant_id=$1 AND agent_id=$2 AND operation_id=$3 AND sandbox_id IS NULL
                        """,
                        tenant,
                        agent,
                        op,
                    )
                raise
        else:
            sandbox = await provider.create(request_key=str(agent), agent_id=agent)
        await db.execute(
            """
            UPDATE managed_agents SET sandbox_id=$3 WHERE tenant_id=$1 AND agent_id=$2 AND operation_id=$4
        """,
            tenant,
            agent,
            sandbox,
            op,
        )
    if action == "delete":
        await provider.delete(sandbox)
        await wait_status(provider, sandbox, "missing")
        return "deleted"
    if action in {"stop", "restart"} and not row["restart_stopped"]:
        if await provider.status(sandbox) != "stopped":
            await provider.stop(sandbox)
        await wait_status(provider, sandbox, "stopped")
        if action == "stop":
            return "stopped"
        await db.execute(
            "UPDATE managed_agent_operations SET restart_stopped=true WHERE tenant_id=$1 AND id=$2", tenant, op
        )
    if action in {"start", "restart"}:
        await provider.start(sandbox)
    await wait_status(provider, sandbox, "ready")
    if isinstance(provider, BoatProvider):
        await provider.prepare(sandbox, agent_id=agent)
    else:
        await provider.prepare(sandbox)
    await check_health(provider, sandbox, agent)
    return "ready"


async def check_health(provider: ManagedProvider, sandbox: str, agent_id: UUID) -> None:
    health = await provider.command(sandbox, "health", {})
    if health.get("agent_id") != str(agent_id):
        raise ProviderError("runtime_binding_mismatch")
    release = provider.config.release if isinstance(provider, BoatProvider) else None
    expected_engine = "pi" if isinstance(provider, BoatProvider) else "simulated"
    if not (
        health.get("ready") is True
        and health.get("protocol") == RUNTIME_PROTOCOL
        and health.get("runtime_version") == (release.version if release else FAKE_RUNTIME_VERSION)
        and health.get("engine") == expected_engine
    ):
        raise ProviderError("runtime_health_failed", retryable=True)


async def finish(tenant: UUID, row: dict, state: str, error: ProviderError | None = None) -> None:
    agent, op = row["agent_id"], row["operation_id"]
    async with db.transaction():
        await lock_roster(tenant)
        changed = await db.execute_count(
            """
            UPDATE managed_agent_operations SET state=$3,error_code=$4,retryable=$5
            WHERE tenant_id=$1 AND id=$2 AND state='pending'
        """,
            tenant,
            op,
            "failed" if error else "done",
            error.code if error else None,
            bool(error and (error.retryable or error.code in {"billing_required", "trial_auto_stop_required"})),
        )
        if not changed:
            return
        await db.execute(
            """
            UPDATE managed_agents SET state=$3,error_code=$4 WHERE tenant_id=$1 AND agent_id=$2 AND operation_id=$5
        """,
            tenant,
            agent,
            state,
            error.code if error else None,
            op,
        )
        status = {"ready": "ready", "stopped": "paused"}.get(state, "offline")
        await db.execute(
            """
            UPDATE agents SET status=$3, paused_at=CASE WHEN $3='paused' THEN now() END,
                archived_at=CASE WHEN $4 THEN now() END WHERE tenant_id=$1 AND id=$2
        """,
            tenant,
            agent,
            status,
            state == "deleted",
        )
        if state == "deleted":
            await db.execute(
                """
                UPDATE agents SET reports_to=(SELECT id FROM agents WHERE tenant_id=$1 AND is_orchestrator)
                WHERE tenant_id=$1 AND reports_to=$2 AND archived_at IS NULL
            """,
                tenant,
                agent,
            )
        await publish_state(tenant, agent, state)


@job_handler(KIND, max_attempts=5, backoff=0.5, timeout=1500)
async def lifecycle(job: Job) -> None:
    row = await db.fetchrow(
        """
        SELECT m.*, o.action, o.restart_stopped FROM managed_agent_operations o JOIN managed_agents m
            ON m.tenant_id=o.tenant_id AND m.agent_id=o.agent_id AND m.operation_id=o.id
        WHERE o.tenant_id=$1 AND o.id=$2 AND o.state='pending'
    """,
        job.tenant_id,
        UUID(job.payload["operation_id"]),
    )
    if not row:
        return
    try:
        state = await run_operation(job.tenant_id, row)
    except ProviderError as exc:
        if exc.retryable and job.attempts < job.max_attempts:
            raise JobRetry(exc.code, delay=exc.retry_after) from None
        await finish(job.tenant_id, row, "failed", exc)
        if exc.detail:
            logger.warning("Managed runtime operation failed: %s", exc.detail)
        raise JobFailed(exc.code) from None
    await finish(job.tenant_id, row, state)


@recurring("managed_agents.reconcile", every=30)
async def reconcile() -> None:
    # An exhausted job can be marked failed by the foundation reaper after a process dies.
    rows = await db.fetch(
        """
        SELECT m.* FROM managed_agents m JOIN managed_agent_operations o
            ON o.tenant_id=m.tenant_id AND o.id=m.operation_id
        JOIN jobs j ON j.tenant_id=m.tenant_id AND j.kind=$1 AND j.dedupe_key=o.id::text
        WHERE o.state='pending' AND j.status IN ('failed','cancelled') ORDER BY o.created_at LIMIT 32
    """,
        KIND,
    )
    for row in rows:
        await finish(row["tenant_id"], row, "failed", ProviderError("worker_interrupted", retryable=True))


@recurring("managed_agents.health", every=30)
async def check_ready_agents() -> None:
    name = configured_provider_name()
    if name is None:
        return
    # Round-robin through the oldest observations, retaining busy/needs-input work status.
    rows = await db.fetch(
        """
        SELECT m.* FROM managed_agents m JOIN agents a ON a.id=m.agent_id AND a.tenant_id=m.tenant_id
        WHERE m.state='ready' AND m.provider=$1 ORDER BY a.last_seen_at NULLS FIRST, m.agent_id LIMIT 16
        """,
        name,
    )
    for row in rows:
        tenant, agent = row["tenant_id"], row["agent_id"]
        provider = get_provider(tenant)
        if provider is None:
            return
        error = None
        try:
            state = await provider.status(row["sandbox_id"])
            if state != "ready":
                raise ProviderError("sandbox_" + state, retryable=state in {"stopped", "provisioning"})
            await check_health(provider, row["sandbox_id"], agent)
        except ProviderError as exc:
            error = exc
        async with db.transaction():
            await lock_roster(tenant)
            current = await db.fetchval(
                """
                SELECT operation_id FROM managed_agents WHERE tenant_id=$1 AND agent_id=$2 AND state='ready' FOR UPDATE
            """,
                tenant,
                agent,
            )
            if current != row["operation_id"]:
                continue
            if error is None:
                await db.execute("UPDATE agents SET last_seen_at=now() WHERE tenant_id=$1 AND id=$2", tenant, agent)
                continue
            # Preserve earlier operation outcomes when independent observations detect an outage.
            op = uuid4()
            await db.execute(
                """
                INSERT INTO managed_agent_operations(tenant_id,agent_id,id,action)
                VALUES ($1,$2,$3,'start')
            """,
                tenant,
                agent,
                op,
            )
            await db.execute(
                "UPDATE managed_agents SET operation_id=$3 WHERE tenant_id=$1 AND agent_id=$2", tenant, agent, op
            )
            await finish(tenant, {**row, "operation_id": op}, "failed", error)
