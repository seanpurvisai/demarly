"""Persist subscriptions and route mailbox events to the exact OAuth grant and agent."""

import json
from datetime import UTC, datetime, timedelta
from uuid import NAMESPACE_URL, UUID, uuid5

from demarly import db, jobs, secrets
from demarly.core.links import LinkContext

EVENT = "demarly.dot.mailbox_updated"
JOB_KIND = "dots.wake"
WORK_SCOPE = "handoffs:work"
MAX_TTL = timedelta(days=1)
VERIFY_CACHE = timedelta(hours=1)
ROTATION_GRACE = timedelta(minutes=5)


def eligible_link(link: dict | None) -> bool:
    return bool(
        link
        and link.get("kind") == "chatgpt"
        and link.get("auth_mode") == "oauth"
        and WORK_SCOPE in link.get("scopes", ())
        and link.get("status") in ("pending", "active")
        and JOB_KIND in jobs.registered_handlers()
    )


async def mailbox_agent(link: LinkContext, agent_public_id: str) -> UUID | None:
    return await db.fetchval(
        """
        SELECT id FROM agents
        WHERE tenant_id = $1 AND link_id = $2 AND public_id = $3 AND adapter_type = 'mailbox'
        """,
        link.tenant_id,
        link.link_id,
        agent_public_id,
    )


def subscription_id(link: LinkContext, grant: UUID, agent_id: UUID, url: str) -> UUID:
    identity = json.dumps([str(link.tenant_id), str(link.link_id), str(grant), str(agent_id), EVENT, url])
    return uuid5(NAMESPACE_URL, identity)


async def stored_subscription(tenant_id: UUID, key: UUID) -> dict | None:
    return await db.fetchrow(
        """
        SELECT verified_at, expires_at, signing_credentials
        FROM event_subscriptions
        WHERE tenant_id = $1 AND id = $2 AND status = 'active'
        """,
        tenant_id,
        key,
    )


def credentials(row: dict) -> dict:
    return json.loads(secrets.decrypt(row["signing_credentials"]))


async def save_subscription(
    link: LinkContext,
    grant: UUID,
    agent_id: UUID,
    key: UUID,
    url: str,
    secret: str,
    ttl_ms: int | None,
    verified_at: datetime,
) -> datetime | None:
    now = datetime.now(UTC)
    ttl = MAX_TTL if ttl_ms is None else timedelta(milliseconds=min(ttl_ms, MAX_TTL // timedelta(milliseconds=1)))
    expires_at = now + ttl
    async with db.transaction():
        from demarly.features.agents import delivery
        from demarly.features.agents.service import lock_roster

        await lock_roster(link.tenant_id)
        await db.advisory_xact_lock(f"dots.subscription:{key}")
        if not await grant_authorized(link, grant, agent_id):
            return None
        row = await stored_subscription(link.tenant_id, key)
        try:
            values = credentials(row) if row and row["expires_at"] > now else {}
        except secrets.SecretsError:
            values = {}
        current = values.get("current")
        if current != secret:
            values = {"current": secret}
            if current:
                values.update(previous=current, previous_until=(now + ROTATION_GRACE).isoformat())
        await db.execute(
            """
            INSERT INTO event_subscriptions
                (id, tenant_id, link_id, grant_id, agent_id, callback_url, signing_credentials,
                 events, expires_at, verified_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, ARRAY[$8]::text[], $9, $10)
            ON CONFLICT (id) DO UPDATE SET
                signing_credentials = EXCLUDED.signing_credentials, status = 'active',
                expires_at = EXCLUDED.expires_at, verified_at = EXCLUDED.verified_at
            WHERE event_subscriptions.tenant_id = EXCLUDED.tenant_id
            """,
            key,
            link.tenant_id,
            link.link_id,
            grant,
            agent_id,
            url,
            secrets.encrypt(json.dumps(values)),
            EVENT,
            expires_at,
            verified_at,
        )
        # A Dot can subscribe after an assignment arrived while it was offline.
        from demarly.features.handoffs.service import kick_agent_queue

        await delivery.start_dot(link, grant, agent_id, key)
        await kick_agent_queue(link.tenant_id, agent_id)
    return expires_at


async def remove_subscription(tenant_id: UUID, key: UUID, *, updated_at: datetime | None = None) -> None:
    await db.execute(
        """
        DELETE FROM event_subscriptions WHERE tenant_id = $1 AND id = $2
            AND ($3::timestamptz IS NULL OR updated_at = $3)
        """,
        tenant_id,
        key,
        updated_at,
    )


# Both admission and delivery recheck the current authority. An expired access
# token can still be refreshed by ChatGPT while the underlying grant is active.
_ACTIVE = """
    FROM event_subscriptions s
    JOIN oauth_grants g ON g.tenant_id = s.tenant_id AND g.id = s.grant_id AND g.link_id = s.link_id
    JOIN agent_links l ON l.tenant_id = s.tenant_id AND l.id = s.link_id
    JOIN agents a ON a.tenant_id = s.tenant_id AND a.link_id = s.link_id AND a.id = s.agent_id
    WHERE s.tenant_id = $1 AND s.link_id = $2 AND s.agent_id = $3
      AND s.status = 'active' AND s.expires_at > now()
      AND s.signing_credentials IS NOT NULL
      AND l.kind = 'chatgpt' AND l.auth_mode = 'oauth' AND l.status IN ('pending', 'active')
      AND 'handoffs:work' = ANY(l.scopes) AND 'handoffs:work' = ANY(g.scopes)
      AND g.status = 'active' AND greatest(g.access_expires_at, g.refresh_expires_at) > now()
      AND a.adapter_type = 'mailbox' AND a.paused_at IS NULL AND a.status <> 'paused'
      AND NOT EXISTS (
          SELECT 1 FROM connect_attempts c WHERE c.tenant_id = s.tenant_id AND c.link_id = s.link_id
            AND c.product = 'openai_dot' AND (
                c.registration_grant_id IS DISTINCT FROM g.id OR c.dot_subscription_id IS DISTINCT FROM s.id
                OR c.proof_kind IS DISTINCT FROM 'dot'
            )
      )
"""


async def grant_authorized(link: LinkContext, grant: UUID, agent_id: UUID) -> bool:
    return bool(
        await db.fetchval(
            """
        SELECT true FROM oauth_grants g
        JOIN agent_links l ON l.tenant_id = g.tenant_id AND l.id = g.link_id
        JOIN agents a ON a.tenant_id = g.tenant_id AND a.link_id = g.link_id
        WHERE g.tenant_id = $1 AND g.link_id = $2 AND g.id = $3 AND a.id = $4
          AND g.status = 'active' AND g.access_expires_at > now()
          AND l.status IN ('pending', 'active') AND l.kind = 'chatgpt' AND l.auth_mode = 'oauth'
          AND 'handoffs:work' = ANY(l.scopes) AND 'handoffs:work' = ANY(g.scopes)
          AND NOT EXISTS (
              SELECT 1 FROM connect_attempts c WHERE c.tenant_id = g.tenant_id AND c.link_id = g.link_id
                AND c.product = 'openai_dot' AND c.registration_grant_id IS DISTINCT FROM g.id
          )
        """,
            link.tenant_id,
            link.link_id,
            grant,
            agent_id,
        )
    )


async def subscription_active(tenant_id: UUID, link_id: UUID, agent_id: UUID, key: UUID) -> bool:
    return bool(await db.fetchval(f"SELECT true {_ACTIVE} AND s.id = $4", tenant_id, link_id, agent_id, key))


async def can_wake(tenant_id: UUID, agent_id: UUID, link: dict | None) -> bool:
    if not eligible_link(link):
        return False
    return bool(await db.fetchval(f"SELECT EXISTS (SELECT 1 {_ACTIVE})", tenant_id, link["id"], agent_id))


async def enqueue_wakes(tenant_id: UUID, link_id: UUID, handoff_id: UUID) -> int:
    handoff = await db.fetchrow(
        """
        SELECT agent_id, dispatch_attempts FROM handoffs
        WHERE tenant_id = $1 AND link_id = $2 AND id = $3 AND state = 'sent'
        """,
        tenant_id,
        link_id,
        handoff_id,
    )
    if handoff is None:
        return 0
    rows = await db.fetch(f"SELECT s.id {_ACTIVE}", tenant_id, link_id, handoff["agent_id"])
    attempt = handoff["dispatch_attempts"]
    for row in rows:
        await jobs.enqueue(
            JOB_KIND,
            {"subscription": str(row["id"]), "handoff": str(handoff_id), "attempt": attempt},
            tenant_id=tenant_id,
            dedupe_key=f"{row['id']}:{handoff_id}:{attempt}",
        )
    return len(rows)


async def delivery_target(tenant_id: UUID, handoff_id: UUID, key: UUID, attempt: int) -> dict | None:
    handoff = await db.fetchrow(
        """
        SELECT link_id, agent_id, public_id, sent_at FROM handoffs
        WHERE tenant_id = $1 AND id = $2 AND dispatch_attempts = $3
          AND state = 'sent' AND lease_expires_at > now()
        """,
        tenant_id,
        handoff_id,
        attempt,
    )
    if handoff is None:
        return None
    row = await db.fetchrow(
        f"""
        SELECT s.callback_url, s.updated_at, s.signing_credentials, a.public_id AS agent_public_id
        {_ACTIVE} AND s.id = $4
        """,
        tenant_id,
        handoff["link_id"],
        handoff["agent_id"],
        key,
    )
    return {**row, **handoff} if row else None
