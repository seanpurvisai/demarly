import json
from dataclasses import dataclass
from secrets import token_urlsafe
from uuid import UUID, uuid4

from demarly import db, secrets
from demarly.auth import Principal
from demarly.core import links
from demarly.errors import ApiError, BadRequest, Conflict, NotFound, Unauthorized
from demarly.features.agents import connect_service, delivery
from demarly.features.agents.connect_schemas import ConnectCreate
from demarly.features.agents.service import lock_roster
from demarly.features.handoffs import service as handoffs

from . import releases, setup_message
from .schemas import ONLINE, CreateLink, Redeem, Release

_DEVICE = """
    SELECT d.*, l.status, l.public_id, l.label, l.created_by, l.scopes, a.public_id AS agent_public_id
    FROM vps_devices d JOIN agent_links l ON l.tenant_id = d.tenant_id AND l.id = d.link_id
    LEFT JOIN agents a ON a.tenant_id = d.tenant_id AND a.id = d.agent_id AND a.link_id = d.link_id
    WHERE d.tenant_id = $1
"""
_DENIED = "This VPS connector credential is unavailable."
_REDEEM_DENIED = "This pairing code is invalid or expired for the selected harness."


@dataclass(frozen=True)
class Device:
    tenant_id: UUID
    link_id: UUID
    socket_hash: str = ""


async def lock(tenant_id: UUID, link_id: UUID) -> dict | None:
    return await db.fetchrow(_DEVICE + " AND d.link_id = $2 FOR UPDATE OF d FOR NO KEY UPDATE OF l", tenant_id, link_id)


async def list_links(tenant_id: UUID) -> list[dict]:
    rows = await db.fetch(_DEVICE + " ORDER BY l.created_at", tenant_id)
    cutoff = handoffs.utcnow().timestamp() - ONLINE
    return [
        {
            "id": row["link_id"],
            "public_id": row["public_id"],
            "label": row["label"],
            "status": row["status"],
            "harness": row["harness"],
            "agent_id": row["agent_public_id"],
            "last_seen_at": row["last_seen_at"],
            "online": bool(
                row["status"] == "active"
                and row["connection_id"]
                and row["last_seen_at"]
                and row["last_seen_at"].timestamp() > cutoff
            ),
        }
        for row in rows
    ]


async def issue(tenant_id: UUID, link_id: UUID, harness: str, template: str | None = None) -> dict:
    code = "dvp_" + token_urlsafe(24)
    expires = await db.fetchval(
        """
        UPDATE vps_devices SET code_hash = $3, code_expires_at = now() + interval '10 minutes'
        WHERE tenant_id = $1 AND link_id = $2 RETURNING code_expires_at
        """,
        tenant_id,
        link_id,
        links.hash_token(code),
    )
    ticket = {"link_id": link_id, "code": code, "code_expires_at": expires}
    message = setup_message.attempt_message(ticket, harness, template)
    await db.execute(
        """
        UPDATE connect_attempts SET pairing_expires_at = $3, pairing_message_ciphertext = $4
        WHERE tenant_id = $1 AND link_id = $2
        """,
        tenant_id,
        link_id,
        expires,
        secrets.encrypt(json.dumps({"message": message, "code": code})),
    )
    return ticket


async def enroll_attempt(tenant_id: UUID, link_id: UUID, product: str, release: Release | None) -> None:
    harness = "hermes" if product == "hermes" else "mailbox"
    await db.execute(
        """
        INSERT INTO vps_devices (tenant_id, link_id, harness, code_expires_at) VALUES ($1, $2, $3, now())
        """,
        tenant_id,
        link_id,
        harness,
    )
    await issue(tenant_id, link_id, harness, setup_message.prepare(release or releases.default_release()))


async def create(principal: Principal, body: CreateLink) -> dict:
    scopes = links.normalize_scopes(body.scopes)
    if "handoffs:delegate" in scopes or (body.harness == "hermes" and "handoffs:work" in scopes):
        raise BadRequest("This connector cannot use those handoff scopes.")
    if body.harness == "mailbox":
        scopes = sorted({*scopes, "handoffs:work"})
    async with db.transaction():
        attempt = await connect_service.create_attempt(
            principal,
            ConnectCreate(product="hermes" if body.harness == "hermes" else "custom", release=body.release),
            label=body.label,
            scopes=scopes,
        )
        row = await connect_service._require(principal.tenant_id, attempt.id)
        code = json.loads(secrets.decrypt(row["pairing_message_ciphertext"]))["code"]
        return {"link_id": attempt.link_id, "code": code, "code_expires_at": attempt.pairing_expires_at}


async def repair(tenant_id: UUID, link_id: UUID, template: str | None = None) -> dict:
    async with db.transaction():
        await lock_roster(tenant_id)
        row = await lock(tenant_id, link_id)
        if row is None or row["status"] not in ("pending", "active"):
            raise NotFound("VPS link is unavailable.")
        attempt = await db.fetchrow(f"{connect_service._ATTEMPTS} AND c.link_id = $2", tenant_id, link_id)
        if not attempt or (not attempt["agent_id"] and attempt["expires_at"] <= handoffs.utcnow()):
            raise Conflict("Start a new connection attempt.", code="registration_closed")
        return await issue(tenant_id, link_id, row["harness"], template)


async def rate_limit(peer: str) -> None:
    attempts = await db.fetchval(
        """
        INSERT INTO vps_redemptions (peer_hash, minute, attempts) VALUES ($1, date_trunc('minute', now()), 1)
        ON CONFLICT (peer_hash) DO UPDATE SET minute = EXCLUDED.minute,
          attempts = CASE WHEN vps_redemptions.minute = EXCLUDED.minute
                       THEN least(vps_redemptions.attempts + 1, 13) ELSE 1 END
        RETURNING attempts
        """,
        links.hash_token(peer),
    )
    if attempts > 12:
        raise ApiError(
            "Too many VPS pairing requests.",
            status_code=429,
            code="rate_limited",
            headers={"Retry-After": "60"},
        )


async def redeem(body: Redeem, peer: str) -> dict:
    await rate_limit(peer)
    digest = links.hash_token(body.code)
    socket = "dvs_" + token_urlsafe(32)
    async with db.transaction():
        identity = await db.fetchrow("SELECT tenant_id, link_id FROM vps_devices WHERE code_hash = $1", digest)
        if identity is None:
            raise Unauthorized(_REDEEM_DENIED)
        tenant_id, link_id = identity["tenant_id"], identity["link_id"]
        await lock_roster(tenant_id)
        row = await lock(tenant_id, link_id)
        attempt = await db.fetchrow(f"{connect_service._ATTEMPTS} AND c.link_id = $2", tenant_id, link_id)
        if (
            row is None
            or attempt is None
            or (attempt["agent_id"] is not None and attempt["bound_link_id"] != link_id)
            or (
                attempt["agent_id"] is None
                and (
                    attempt["phase"] not in connect_service.REGISTRATION_PHASES
                    or attempt["expires_at"] <= handoffs.utcnow()
                )
            )
            or row["code_hash"] != digest
            or row["harness"] != body.harness
            or row["status"] not in ("pending", "active")
            or row["code_expires_at"] <= handoffs.utcnow()
        ):
            raise Unauthorized(_REDEEM_DENIED)
        if row["mcp_token_id"]:
            await links.revoke_token(tenant_id, row["mcp_token_id"])
        # The token can narrow through link controls, but cannot grow beyond this pairing's scopes.
        # Hermes receives work over the socket. Only the mailbox driver uses MCP worker tools.
        allowed = {"kb:read", "kb:write", "connectors:read", "connectors:write"}
        if row["harness"] == "mailbox":
            allowed.add("handoffs:work")
        token, plaintext = await links.mint_token(
            tenant_id,
            link_id,
            name="VPS connector",
            scopes=sorted(allowed.intersection(row["scopes"])),
        )
        await db.execute(
            """
            UPDATE vps_devices SET code_hash = NULL, socket_hash = $3, mcp_token_id = $4, connection_id = NULL
            WHERE tenant_id = $1 AND link_id = $2
            """,
            tenant_id,
            link_id,
            links.hash_token(socket),
            token["id"],
        )
        await fence_runs(tenant_id, link_id)
        await presence(row, online=False)
        await db.execute(
            """
            UPDATE connect_attempts SET pairing_message_ciphertext = NULL, pairing_expires_at = NULL
            WHERE tenant_id = $1 AND link_id = $2
            """,
            tenant_id,
            link_id,
        )
        if attempt["phase"] == "waiting":
            await connect_service._advance(attempt, "authorized")
        elif attempt["agent_id"] is not None:
            await delivery.fallback(attempt, "vps_repaired")
    public_id = row["public_id"]
    return {
        "link_public_id": public_id,
        "socket_token": socket,
        "mcp_token": plaintext,
        "websocket_path": f"/api/vps/ws/{public_id}",
        "mcp_path": f"/mcp/l/{public_id}",
    }


async def paired_registration(link: links.LinkContext) -> dict:
    row = await lock(link.tenant_id, link.link_id)
    token_id = link.token_id
    if (
        row is None
        or row["status"] != "active"
        or token_id is None
        or row["mcp_token_id"] != token_id
        or not await db.fetchval(
            """
            SELECT true FROM link_tokens WHERE tenant_id = $1 AND link_id = $2 AND id = $3
              AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())
            """,
            link.tenant_id,
            link.link_id,
            token_id,
        )
    ):
        raise Unauthorized(_DENIED)
    return row


async def bind_registration(attempt: dict, device: dict) -> None:
    if device["agent_id"] is None:
        await db.execute(
            "UPDATE vps_devices SET agent_id = $3 WHERE tenant_id = $1 AND link_id = $2",
            device["tenant_id"],
            device["link_id"],
            attempt["agent_id"],
        )
    if attempt["error_code"] == "vps_repaired" or (
        attempt["phase"] == "connected" and "testing_wake" not in attempt["phase_timestamps"]
    ):
        await delivery.start_vps(attempt, device["harness"])


async def socket_status(device: Device) -> dict:
    async with db.transaction():
        row = await current(device)
        return {
            "agent_id": row["agent_public_id"],
            "online": bool(
                row["connection_id"]
                and row["last_seen_at"]
                and (handoffs.utcnow() - row["last_seen_at"]).total_seconds() < ONLINE
            ),
        }


async def authenticate(public_id: str, credential: str) -> Device | None:
    if not credential.startswith("dvs_") or len(credential) > 128:
        return None
    digest = links.hash_token(credential)
    row = await db.fetchrow(
        """
        SELECT d.tenant_id, d.link_id FROM vps_devices d JOIN agent_links l
          ON l.tenant_id = d.tenant_id AND l.id = d.link_id
        WHERE d.socket_hash = $1 AND l.public_id = $2 AND l.status = 'active'
        """,
        digest,
        public_id,
    )
    return Device(row["tenant_id"], row["link_id"], digest) if row else None


async def current(device: Device) -> dict:
    row = await lock(device.tenant_id, device.link_id)
    if (
        row is None
        or not row["agent_public_id"]
        or row["status"] != "active"
        or row["socket_hash"] != device.socket_hash
    ):
        raise Unauthorized(_DENIED)
    return row


async def open_connection(device: Device) -> tuple[UUID, str]:
    connection_id = uuid4()
    async with db.transaction():
        row = await current(device)
        await db.execute(
            """
            UPDATE vps_devices SET connection_id = $3, last_seen_at = now() WHERE tenant_id = $1 AND link_id = $2
            """,
            device.tenant_id,
            device.link_id,
            connection_id,
        )
        await presence(row, online=True)
        return connection_id, row["agent_public_id"]


async def presence(row: dict, *, online: bool) -> None:
    if not row["agent_id"]:
        return
    tenant_id = row["tenant_id"]
    agent = await db.fetchrow(
        "SELECT * FROM agents WHERE tenant_id = $1 AND id = $2 AND link_id = $3",
        tenant_id,
        row["agent_id"],
        row["link_id"],
    )
    if not agent:
        return
    if online:
        await handoffs.mark_agent_present(tenant_id, agent)
        await handoffs.sync_agent_status(tenant_id, agent["id"])
        await handoffs.kick_agent_queue(tenant_id, agent["id"])
    elif row["harness"] == "hermes" or row["status"] == "revoked":
        await handoffs.set_agent_status(tenant_id, agent["id"], "offline")


async def disconnect(tenant_id: UUID, link_id: UUID, connection_id: UUID) -> None:
    async with db.transaction():
        row = await lock(tenant_id, link_id)
        if row is None or row["connection_id"] != connection_id:
            return
        await db.execute(
            "UPDATE vps_devices SET connection_id = NULL WHERE tenant_id = $1 AND link_id = $2",
            tenant_id,
            link_id,
        )
        await presence(row, online=False)


async def fence_runs(tenant_id: UUID, link_id: UUID) -> None:
    await db.execute(
        "UPDATE vps_runs SET lease_expires_at = least(lease_expires_at, now()) WHERE tenant_id = $1 AND link_id = $2",
        tenant_id,
        link_id,
    )


async def revoke(tenant_id: UUID, link_id: UUID, *, retire: bool) -> None:
    async with db.transaction():
        await lock_roster(tenant_id)
        row = await lock(tenant_id, link_id)
        if row is None:
            raise NotFound("VPS link not found.")
        if retire:
            await links.revoke_link(tenant_id, link_id)
            row["status"] = "revoked"
        await db.execute(
            """
            UPDATE vps_devices SET socket_hash = NULL, code_hash = NULL, connection_id = NULL
            WHERE tenant_id = $1 AND link_id = $2
            """,
            tenant_id,
            link_id,
        )
        await fence_runs(tenant_id, link_id)
        await presence(row, online=False)
        attempt = await db.fetchrow(f"{connect_service._ATTEMPTS} AND c.link_id = $2", tenant_id, link_id)
        if attempt and attempt["agent_id"] and attempt["proof_kind"] in ("vps_hermes", "vps_mailbox"):
            await delivery.fallback(attempt, "vps_socket_revoked", disconnected=retire)
