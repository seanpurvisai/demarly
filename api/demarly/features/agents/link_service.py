"""REST link metadata, credential lifecycle, and wake verification."""

import asyncio
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx

from demarly import db, net, secrets
from demarly.activity import log_activity
from demarly.auth import Principal
from demarly.config import get_settings
from demarly.core import links
from demarly.errors import BadRequest, Conflict, NotFound
from demarly.events import TOPIC_TENANT, publish

from .schemas import Link, LinkCreate, LinkPatch, MintedToken, Token, TokenCreate, VerifyResult, WakeInput
from .service import lock_roster


def mcp_url(public_id: str) -> str:
    return f"{get_settings().public_api_url.rstrip('/')}/mcp/l/{public_id}"


def _wake_secret(link_id: UUID) -> str:
    return f"link/{link_id}/wake_key"


async def _link_views(tenant_id: UUID, rows: list[dict]) -> list[Link]:
    if not rows:
        return []
    metadata = await db.fetch(
        """
        SELECT l.id,
            (SELECT count(*) FROM agents a WHERE a.tenant_id = l.tenant_id AND a.link_id = l.id) AS agent_count,
            (SELECT count(*) FROM link_tokens t WHERE t.tenant_id = l.tenant_id AND t.link_id = l.id) AS token_count,
            (SELECT created_at FROM activity_log a
             WHERE a.tenant_id = l.tenant_id AND a.actor_id = l.id AND a.actor_type = 'link'
               AND a.action = 'mcp.call' AND a.entity_id = 'demarly_whoami'
               AND a.details @> '{"ok":true}'::jsonb
             ORDER BY a.created_at DESC LIMIT 1) AS last_check_in_at,
            EXISTS (SELECT 1 FROM secrets s WHERE s.tenant_id = l.tenant_id
                    AND s.name = 'link/' || l.id::text || '/wake_key') AS has_key
        FROM agent_links l WHERE l.tenant_id = $1 AND l.id = ANY($2::uuid[])
        """,
        tenant_id,
        [row["id"] for row in rows],
    )
    by_id = {row["id"]: row for row in metadata}
    result = []
    for row in rows:
        counts = by_id[row["id"]]
        wake_url = row["wake"].get("url")
        result.append(
            Link.model_validate(
                {
                    **row,
                    "write_policy": row["config"].get("write_policy", "require_approval"),
                    "wake": {"url": wake_url, "has_key": counts["has_key"]} if wake_url else None,
                    "mcp_url": mcp_url(row["public_id"]),
                    "agent_count": counts["agent_count"],
                    "token_count": counts["token_count"],
                    "last_check_in_at": counts["last_check_in_at"],
                }
            )
        )
    return result


async def require_link(tenant_id: UUID, link_id: UUID) -> dict:
    row = await links.get_link(tenant_id, link_id)
    if row is None:
        raise NotFound("Link not found.")
    return row


async def list_links(tenant_id: UUID) -> list[Link]:
    return await _link_views(tenant_id, await links.list_links(tenant_id))


async def link_view(tenant_id: UUID, link_id: UUID) -> Link:
    return (await _link_views(tenant_id, [await require_link(tenant_id, link_id)]))[0]


async def _publish_link(tenant_id: UUID, row: dict) -> Link:
    link = (await _link_views(tenant_id, [row]))[0]
    await publish(tenant_id, TOPIC_TENANT, {"link": link.model_dump(mode="json")}, event="link")
    return link


def _wake_config(wake: WakeInput | None) -> dict:
    if wake is None:
        return {}
    net.check_url(wake.url)
    return {"url": wake.url}


async def _save_wake(tenant_id: UUID, link_id: UUID, wake: WakeInput | None) -> None:
    name = _wake_secret(link_id)
    if wake is None:
        await secrets.delete_secret(tenant_id, name)
    else:
        await secrets.put_secret(tenant_id, name, wake.key)


async def _audit(principal: Principal, action: str, entity_id: UUID, *, link_id: UUID | None = None) -> None:
    await log_activity(
        principal.tenant_id,
        actor_type="user",
        actor_id=principal.user_id,
        action=action,
        entity_type=action.split(".", 1)[0],
        entity_id=entity_id,
        details={"link_id": str(link_id)} if link_id else None,
    )


async def create_link(principal: Principal, body: LinkCreate, *, connect_defaults: bool = False) -> Link:
    tenant_id = principal.tenant_id
    wake = _wake_config(body.wake)
    config = {"write_policy": body.write_policy}
    if connect_defaults:
        config = {"write_policy": "require_approval", "connect_default_scopes": body.scopes}
    async with db.transaction():
        row = await links.create_link(
            tenant_id,
            kind=body.kind,
            label=body.label,
            scopes=body.scopes,
            auth_mode=body.auth_mode,
            wake=wake,
            config=config,
            created_by=principal.user_id,
        )
        if body.wake is not None:
            await _save_wake(tenant_id, row["id"], body.wake)
        await _audit(principal, "link.created", row["id"])
        return await _publish_link(tenant_id, row)


async def update_link(principal: Principal, link_id: UUID, body: LinkPatch) -> Link:
    tenant_id = principal.tenant_id
    has_wake = "wake" in body.model_fields_set
    async with db.transaction():
        await lock_roster(tenant_id)
        current = await require_link(tenant_id, link_id)
        if current["status"] == "revoked":
            raise Conflict("This link is revoked.", code="link_revoked")
        if current["config"].get("connect_default_scopes") and body.write_policy == "allow":
            raise BadRequest("App changes on this link require your approval.")
        config = None
        if body.write_policy is not None:
            config = {**current["config"], "write_policy": body.write_policy}
        row = await links.update_link(
            tenant_id,
            link_id,
            label=body.label,
            scopes=body.scopes,
            status=body.status,
            config=config,
            wake=_wake_config(body.wake) if has_wake else None,
        )
        if has_wake:
            await _save_wake(tenant_id, link_id, body.wake)
        await _audit(principal, "link.updated", link_id)
        return await _publish_link(tenant_id, row)


async def delete_link(principal: Principal, link_id: UUID) -> None:
    tenant_id = principal.tenant_id
    async with db.transaction():
        await lock_roster(tenant_id)
        current = await require_link(tenant_id, link_id)
        if current["status"] == "revoked":
            return
        tokens = await links.list_tokens(tenant_id, link_id)
        row = await links.revoke_link(tenant_id, link_id)
        await db.execute("UPDATE agents SET link_id = NULL WHERE tenant_id = $1 AND link_id = $2", tenant_id, link_id)
        await _save_wake(tenant_id, link_id, None)
        for token in tokens:
            if token["revoked_at"] is None:
                await _audit(principal, "token.revoked", token["id"], link_id=link_id)
        await _audit(principal, "link.revoked", link_id)
        await _publish_link(tenant_id, row)


async def list_tokens(tenant_id: UUID, link_id: UUID) -> list[Token]:
    await require_link(tenant_id, link_id)
    return [Token.model_validate(row) for row in await links.list_tokens(tenant_id, link_id)]


async def mint_token(principal: Principal, link_id: UUID, body: TokenCreate) -> MintedToken:
    tenant_id = principal.tenant_id
    async with db.transaction():
        await lock_roster(tenant_id)
        row, plaintext = await links.mint_token(
            tenant_id,
            link_id,
            name=body.name,
            scopes=body.scopes,
            ttl_days=body.ttl_days,
            created_by=principal.user_id,
        )
        await _audit(principal, "token.created", row["id"], link_id=link_id)
        await _publish_link(tenant_id, await require_link(tenant_id, link_id))
        return MintedToken(token=Token.model_validate(row), secret=plaintext)


async def revoke_token(principal: Principal, link_id: UUID, token_id: UUID) -> None:
    tenant_id = principal.tenant_id
    async with db.transaction():
        await lock_roster(tenant_id)
        link = await require_link(tenant_id, link_id)
        token = await db.fetchrow(
            "SELECT revoked_at FROM link_tokens WHERE tenant_id = $1 AND link_id = $2 AND id = $3",
            tenant_id,
            link_id,
            token_id,
        )
        if token is None:
            raise NotFound("Token not found.")
        if token["revoked_at"] is None:
            await links.revoke_token(tenant_id, token_id)
            await _audit(principal, "token.revoked", token_id, link_id=link_id)
            await _publish_link(tenant_id, link)


async def verify_link(tenant_id: UUID, link_id: UUID) -> VerifyResult:
    started_at = datetime.now(UTC)
    # Read the URL and key together so rotation cannot pair an old URL with a new key.
    async with db.transaction():
        await lock_roster(tenant_id)
        link = await require_link(tenant_id, link_id)
        url = link["wake"].get("url")
        if not url or link["status"] not in {"pending", "active"}:
            return VerifyResult(wake="none", started_at=started_at)
        try:
            key = await secrets.get_secret(tenant_id, _wake_secret(link_id))
        except secrets.SecretsError:
            key = None
    if not key:
        return VerifyResult(wake="failed", detail="Wake key is unavailable.", started_at=started_at)
    # A wake is addressed to an agent by name. Use the first agent behind the link when there is one.
    agent_name = (
        await db.fetchval(
            "SELECT name FROM agents WHERE tenant_id = $1 AND link_id = $2 ORDER BY created_at LIMIT 1",
            tenant_id,
            link_id,
        )
        or ""
    )
    payload = {
        "schema": "demarly.wake.v1",
        "kind": "verify",
        "link": link["public_id"],  # public id, as in every other wake (see adapters/mailbox.py)
        "agent": agent_name,
        "handoff": None,
        "correlation": str(uuid4()),
    }
    try:
        async with (
            asyncio.timeout(10),
            net.safe_client(timeout=10) as client,
            client.stream("POST", url, json=payload, headers={"Authorization": f"Bearer {key}"}) as response,
        ):
            code = response.status_code
    except (TimeoutError, httpx.HTTPError, httpx.InvalidURL, net.UnsafeUrlError):
        return VerifyResult(wake="failed", detail="Wake request failed.", started_at=started_at)
    if code != 200:
        return VerifyResult(wake="failed", detail=f"Wake returned HTTP {code}.", started_at=started_at)
    return VerifyResult(wake="sent", started_at=started_at)
