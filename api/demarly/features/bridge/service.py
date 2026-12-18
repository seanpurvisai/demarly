from __future__ import annotations

from dataclasses import dataclass
from secrets import token_urlsafe
from uuid import UUID, uuid4

from demarly import db
from demarly.auth import Principal
from demarly.core import links
from demarly.errors import Conflict, NotFound, Unauthorized
from demarly.features.agents import service as agents
from demarly.features.agents.schemas import AgentCreate
from demarly.features.handoffs import service as handoffs

from .schemas import ONLINE, Hello

SCOPES = ["kb:read", "kb:write", "connectors:read", "connectors:write"]
PRODUCTS = {"claude": ("Claude Code", "claude_code"), "codex": ("Codex", "codex")}

_DEVICES = """
    SELECT d.tenant_id, d.link_id AS id, l.public_id, l.label, l.status, l.created_by,
           d.enrolled_at, d.last_seen_at, d.connection_id, d.credential_hash IS NOT NULL AS has_credential,
           l.status = 'active' AND d.connection_id IS NOT NULL
               AND d.last_seen_at > now() - make_interval(secs => $2) AS online
    FROM bridge_devices d JOIN agent_links l ON d.tenant_id = l.tenant_id AND d.link_id = l.id
    WHERE d.tenant_id = $1
"""


@dataclass(frozen=True)
class Device:
    tenant_id: UUID
    link_id: UUID
    public_id: str


async def list_links(tenant_id: UUID, link_id: UUID | None = None) -> list[dict]:
    devices = await db.fetch(
        _DEVICES + " AND ($3::uuid IS NULL OR d.link_id = $3) ORDER BY d.created_at, d.link_id",
        tenant_id,
        ONLINE,
        link_id,
    )
    harnesses = await db.fetch(
        """
        SELECT link_id, kind, version, agent_id FROM bridge_harnesses
        WHERE tenant_id = $1 AND detected AND ($2::uuid IS NULL OR link_id = $2) ORDER BY kind
        """,
        tenant_id,
        link_id,
    )
    return [
        {
            **{key: row[key] for key in ("id", "public_id", "label", "status", "enrolled_at", "last_seen_at")},
            "online": bool(row["online"]),
            "harnesses": [
                {key: h[key] for key in ("kind", "version", "agent_id")} for h in harnesses if h["link_id"] == row["id"]
            ],
        }
        for row in devices
    ]


async def create_link(principal: Principal, label: str) -> dict:
    code = "dbe_" + token_urlsafe(24)
    async with db.transaction():
        link = await links.create_link(
            principal.tenant_id,
            kind="bridge",
            label=label,
            scopes=SCOPES,
            created_by=principal.user_id,
        )
        expires_at = await db.fetchval(
            """
            INSERT INTO bridge_devices (tenant_id, link_id, enrollment_hash, enrollment_expires_at)
            VALUES ($1, $2, $3, now() + interval '10 minutes') RETURNING enrollment_expires_at
            """,
            principal.tenant_id,
            link["id"],
            links.hash_token(code),
        )
        (view,) = await list_links(principal.tenant_id, link["id"])
    return {"link": view, "code": code, "code_expires_at": expires_at}


async def enroll(code: str) -> dict:
    credential = "dbr_" + token_urlsafe(32)
    code_hash = links.hash_token(code)
    async with db.transaction():
        identity = await db.fetchrow(
            "SELECT tenant_id, link_id FROM bridge_devices WHERE enrollment_hash = $1",
            code_hash,
        )
        if identity is None:
            raise Unauthorized("This enrollment code is invalid or expired.")
        device = await db.fetchrow(
            """
            SELECT l.public_id FROM bridge_devices d
            JOIN agent_links l ON d.tenant_id = l.tenant_id AND d.link_id = l.id
            WHERE d.tenant_id = $1 AND d.link_id = $2 AND d.enrollment_hash = $3
              AND d.enrollment_expires_at > now() AND d.enrolled_at IS NULL AND l.status = 'pending'
            FOR UPDATE OF d, l
            """,
            identity["tenant_id"],
            identity["link_id"],
            code_hash,
        )
        if device is None:
            raise Unauthorized("This enrollment code is invalid or expired.")
        await db.execute(
            """
            UPDATE bridge_devices SET credential_hash = $3, enrolled_at = now()
            WHERE tenant_id = $1 AND link_id = $2
            """,
            identity["tenant_id"],
            identity["link_id"],
            links.hash_token(credential),
        )
    public_id = device["public_id"]
    return {
        "link_public_id": public_id,
        "credential": credential,
        "websocket_path": f"/api/bridge/ws/{public_id}",
    }


async def authenticate(public_id: str, credential: str) -> Device | None:
    if not credential.startswith("dbr_") or len(credential) > 128:
        return None
    # The unique presented digest establishes the tenant before any tenant-scoped operation.
    row = await db.fetchrow(
        """
        SELECT d.tenant_id, d.link_id FROM bridge_devices d
        JOIN agent_links l ON l.tenant_id = d.tenant_id AND l.id = d.link_id
        WHERE d.credential_hash = $1 AND l.public_id = $2 AND l.status IN ('pending', 'active')
        """,
        links.hash_token(credential),
        public_id,
    )
    return Device(row["tenant_id"], row["link_id"], public_id) if row else None


async def locked_device(device: Device) -> dict | None:
    return await db.fetchrow(
        _DEVICES + " AND d.link_id = $3 FOR UPDATE OF d, l",
        device.tenant_id,
        ONLINE,
        device.link_id,
    )


async def revoke(tenant_id: UUID, link_id: UUID) -> None:
    async with db.transaction():
        if await locked_device(Device(tenant_id, link_id, "")) is None:
            raise NotFound("Bridge link not found.")
        await links.revoke_link(tenant_id, link_id)
        await db.execute(
            """
            UPDATE bridge_devices
            SET credential_hash = NULL, enrollment_expires_at = least(enrollment_expires_at, now())
            WHERE tenant_id = $1 AND link_id = $2
            """,
            tenant_id,
            link_id,
        )
        await disconnect(tenant_id, link_id)


async def disconnect(tenant_id: UUID, link_id: UUID, connection_id: UUID | None = None) -> None:
    async with db.transaction():
        changed = await db.execute_count(
            """
            UPDATE bridge_devices SET connection_id = NULL WHERE tenant_id = $1 AND link_id = $2
              AND ($3::uuid IS NULL OR connection_id = $3)
            """,
            tenant_id,
            link_id,
            connection_id,
        )
        if changed:
            await update_presence(tenant_id, link_id, online=False)


async def update_presence(tenant_id: UUID, link_id: UUID, *, online: bool) -> None:
    rows = await db.fetch(
        """
        SELECT a.id, a.status, a.paused_at, h.detected FROM bridge_harnesses h JOIN agents a
          ON a.tenant_id = h.tenant_id AND a.id = h.agent_id AND a.link_id = h.link_id
        WHERE h.tenant_id = $1 AND h.link_id = $2 AND a.adapter_type = 'bridge' AND a.paused_at IS NULL
        """,
        tenant_id,
        link_id,
    )
    for row in rows:
        if online and row["detected"]:
            await handoffs.mark_agent_present(tenant_id, row)
            await handoffs.sync_agent_status(tenant_id, row["id"])
            await handoffs.kick_agent_queue(tenant_id, row["id"])
        elif row["status"] not in ("offline", "paused"):
            await handoffs.set_agent_status(tenant_id, row["id"], "offline")


async def touch(device: Device) -> None:
    await db.execute(
        "UPDATE bridge_devices SET last_seen_at = now() WHERE tenant_id = $1 AND link_id = $2",
        device.tenant_id,
        device.link_id,
    )
    await links.touch_link(device.tenant_id, device.link_id)


async def open_connection(device: Device, hello: Hello) -> UUID:
    tenant_id, link_id = device.tenant_id, device.link_id
    connection_id = uuid4()
    async with db.transaction():
        row = await locked_device(device)
        if row is None or not row["has_credential"] or row["status"] not in ("pending", "active"):
            raise Unauthorized("Bridge link is unavailable.")
        await db.execute(
            """
            UPDATE bridge_devices SET connection_id = $3 WHERE tenant_id = $1 AND link_id = $2
            """,
            tenant_id,
            link_id,
            connection_id,
        )
        await touch(device)
        await db.execute(
            "UPDATE bridge_harnesses SET detected = false WHERE tenant_id = $1 AND link_id = $2",
            tenant_id,
            link_id,
        )
        for harness in hello.harnesses:
            changed = await db.execute_count(
                """
                UPDATE bridge_harnesses SET detected = true, version = $4
                WHERE tenant_id = $1 AND link_id = $2 AND kind = $3
                """,
                tenant_id,
                link_id,
                harness.kind,
                harness.version,
            )
            if changed:
                continue
            name, product = PRODUCTS[harness.kind]
            principal = Principal(row["created_by"], tenant_id, "")
            body = AgentCreate(
                name=name,
                title=f"Local {name} harness",
                product=product,
                adapter_type="bridge",
                link_id=link_id,
            )
            try:
                agent = await agents.create_agent(principal, body)
            except Conflict as exc:
                if exc.code != "agent_name_taken":
                    raise
                agent = await agents.create_agent(
                    principal,
                    body.model_copy(
                        update={"name": f"{name} ({device.public_id})"},
                    ),
                )
            await db.execute(
                """
                INSERT INTO bridge_harnesses (tenant_id, link_id, kind, version, agent_id)
                VALUES ($1, $2, $3, $4, $5)
                """,
                tenant_id,
                link_id,
                harness.kind,
                harness.version,
                agent.id,
            )
        await update_presence(tenant_id, link_id, online=True)
    return connection_id


async def agent_online(tenant_id: UUID, link_id: UUID, agent_id: UUID) -> bool:
    return bool(
        await db.fetchval(
            """
        SELECT true FROM bridge_devices d
        JOIN agent_links l ON d.tenant_id = l.tenant_id AND d.link_id = l.id
        JOIN bridge_harnesses h ON h.tenant_id = d.tenant_id AND h.link_id = d.link_id
        WHERE d.tenant_id = $1 AND d.link_id = $2 AND h.agent_id = $3 AND h.detected
          AND l.status = 'active' AND d.connection_id IS NOT NULL
          AND d.last_seen_at > now() - make_interval(secs => $4)
        """,
            tenant_id,
            link_id,
            agent_id,
            ONLINE,
        )
    )


async def stop_unassigned(tenant_id: UUID, handoff_id: UUID) -> bool:
    return not await db.fetchval(
        "SELECT true FROM bridge_runs WHERE tenant_id = $1 AND handoff_id = $2",
        tenant_id,
        handoff_id,
    )
