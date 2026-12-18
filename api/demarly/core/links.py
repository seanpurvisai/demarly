"""Identity core: links, bearer tokens and scopes.

A link is one credentialed connection from an outside account or host (a Claude account, a Hermes
gateway). Tokens belong to a link. A verified token yields a `LinkContext`, which is the only
source of tenant and link identity on the MCP path.

Tokens look like `dml_<43 url-safe characters>`: a recognisable prefix and 256 random bits, nothing
else. Only the SHA-256 of a token is stored; the plaintext is returned once by `mint_token`.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from demarly import db
from demarly.errors import BadRequest, Forbidden, NotFound
from demarly.ids import TOKEN_PREFIX, new_public_id, new_token

SCOPES: frozenset[str] = frozenset(
    {"kb:read", "kb:write", "connectors:read", "connectors:write", "handoffs:work", "handoffs:delegate"}
)
LINK_KINDS: tuple[str, ...] = ("claude", "chatgpt", "grok", "muse", "hermes", "openclaw", "bridge", "custom")
AUTH_MODES: tuple[str, ...] = ("token", "oauth")
LINK_STATUSES: tuple[str, ...] = ("pending", "active", "disabled", "revoked")

_LINK_COLUMNS = """
    id, tenant_id, public_id, kind, label, status, scopes, auth_mode, last_seen_at, wake, config,
    created_by, revoked_at, created_at, updated_at
"""
# Never select token_hash for callers.
_TOKEN_COLUMNS = """
    id, tenant_id, link_id, name, token_hint, scopes, expires_at, revoked_at, last_used_at, created_by, created_at
"""
_MAX_TOKEN_LENGTH = 200


@dataclass(frozen=True)
class LinkContext:
    tenant_id: UUID
    link_id: UUID
    public_id: str
    kind: str
    scopes: frozenset[str]
    token_id: UUID | None

    def has_scope(self, scope: str) -> bool:
        return scope in self.scopes

    def require_scope(self, scope: str) -> None:
        if scope not in self.scopes:
            raise Forbidden(f"This link does not hold the {scope} scope.", details={"scope": scope})


def normalize_scopes(scopes: Iterable[str]) -> list[str]:
    """Validate against the vocabulary and return a sorted list without duplicates."""
    cleaned = sorted({s.strip() for s in scopes if s and s.strip()})
    unknown = [s for s in cleaned if s not in SCOPES]
    if unknown:
        raise BadRequest(f"Unknown scope: {', '.join(unknown)}.", details={"allowed": sorted(SCOPES)})
    return cleaned


def hash_token(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------------------------
# Links
# --------------------------------------------------------------------------------------------


async def create_link(
    tenant_id: UUID,
    *,
    kind: str,
    label: str,
    scopes: list[str],
    auth_mode: str = "token",
    wake: dict[str, Any] | None = None,
    config: dict[str, Any] | None = None,
    created_by: UUID | None = None,
) -> dict:
    if kind not in LINK_KINDS:
        raise BadRequest(f"Unknown link kind: {kind}.", details={"allowed": list(LINK_KINDS)})
    if auth_mode not in AUTH_MODES:
        raise BadRequest(f"Unknown auth mode: {auth_mode}.", details={"allowed": list(AUTH_MODES)})
    label = label.strip()
    if not label:
        raise BadRequest("A link needs a label.")
    row = await db.fetchrow(
        f"""
        INSERT INTO agent_links (tenant_id, public_id, kind, label, scopes, auth_mode, wake, config, created_by)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
        RETURNING {_LINK_COLUMNS}
        """,
        tenant_id,
        new_public_id("lnk"),
        kind,
        label[:200],
        normalize_scopes(scopes),
        auth_mode,
        wake or {},
        config or {},
        created_by,
    )
    assert row is not None
    return row


async def list_links(tenant_id: UUID, *, include_revoked: bool = False) -> list[dict]:
    return await db.fetch(
        f"""
        SELECT {_LINK_COLUMNS} FROM agent_links
        WHERE tenant_id = $1 AND ($2 OR status <> 'revoked')
        ORDER BY created_at, id
        """,
        tenant_id,
        include_revoked,
    )


async def get_link(tenant_id: UUID, link_id: UUID) -> dict | None:
    return await db.fetchrow(
        f"SELECT {_LINK_COLUMNS} FROM agent_links WHERE tenant_id = $1 AND id = $2", tenant_id, link_id
    )


async def get_link_by_public_id(tenant_id: UUID, public_id: str) -> dict | None:
    return await db.fetchrow(
        f"SELECT {_LINK_COLUMNS} FROM agent_links WHERE tenant_id = $1 AND public_id = $2", tenant_id, public_id
    )


async def update_link(
    tenant_id: UUID,
    link_id: UUID,
    *,
    label: str | None = None,
    scopes: list[str] | None = None,
    status: str | None = None,
    wake: dict[str, Any] | None = None,
    config: dict[str, Any] | None = None,
) -> dict:
    """Change the given fields. Narrowing `scopes` takes effect for existing tokens at once."""
    if status is not None and status not in LINK_STATUSES:
        raise BadRequest(f"Unknown link status: {status}.", details={"allowed": list(LINK_STATUSES)})
    if label is not None and not label.strip():
        raise BadRequest("A link needs a label.")
    row = await db.fetchrow(
        f"""
        UPDATE agent_links SET
            label = coalesce($3, label),
            scopes = coalesce($4, scopes),
            status = coalesce($5, status),
            wake = coalesce($6, wake),
            config = coalesce($7, config),
            revoked_at = CASE WHEN $5 = 'revoked' THEN coalesce(revoked_at, now())
                              WHEN $5 IS NOT NULL THEN NULL ELSE revoked_at END
        WHERE tenant_id = $1 AND id = $2
        RETURNING {_LINK_COLUMNS}
        """,
        tenant_id,
        link_id,
        label.strip()[:200] if label is not None else None,
        normalize_scopes(scopes) if scopes is not None else None,
        status,
        wake,
        config,
    )
    if row is None:
        raise NotFound("Link not found.")
    return row


async def revoke_link(tenant_id: UUID, link_id: UUID) -> dict:
    """Mark the link revoked and revoke all of its tokens. The row stays for the audit trail."""
    async with db.transaction():
        row = await update_link(tenant_id, link_id, status="revoked")
        await db.execute(
            "UPDATE link_tokens SET revoked_at = now() WHERE tenant_id = $1 AND link_id = $2 AND revoked_at IS NULL",
            tenant_id,
            link_id,
        )
    return row


async def touch_link(tenant_id: UUID, link_id: UUID) -> None:
    """Record that the link was just seen (for credentials other than bearer tokens, e.g. OAuth)."""
    await db.execute(
        """
        UPDATE agent_links SET last_seen_at = now(), status = CASE WHEN status = 'pending' THEN 'active' ELSE status END
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id,
        link_id,
    )


def link_context(link: dict, *, scopes: Iterable[str] | None = None, token_id: UUID | None = None) -> LinkContext:
    """Build a `LinkContext` from a link row. `scopes` can only narrow what the link holds."""
    held = frozenset(link["scopes"] or ())
    effective = held if scopes is None else held & frozenset(scopes)
    return LinkContext(
        tenant_id=link["tenant_id"],
        link_id=link["id"],
        public_id=link["public_id"],
        kind=link["kind"],
        scopes=effective,
        token_id=token_id,
    )


# --------------------------------------------------------------------------------------------
# Tokens
# --------------------------------------------------------------------------------------------


async def mint_token(
    tenant_id: UUID,
    link_id: UUID,
    *,
    name: str,
    scopes: list[str] | None = None,
    ttl_days: int | None = 90,
    created_by: UUID | None = None,
) -> tuple[dict, str]:
    """Create a token for the link. Returns the token row and the plaintext, which is shown once.

    `scopes=None` means every scope the link holds, now and later. A list narrows the token and must
    be a subset of the link's scopes. `ttl_days=None` means no expiry.
    """
    link = await get_link(tenant_id, link_id)
    if link is None:
        raise NotFound("Link not found.")
    if link["status"] == "revoked":
        raise BadRequest("This link is revoked.")
    token_scopes: list[str] | None = None
    if scopes is not None:
        token_scopes = normalize_scopes(scopes)
        extra = sorted(set(token_scopes) - set(link["scopes"]))
        if extra:
            raise BadRequest(f"The link does not hold: {', '.join(extra)}.", details={"link_scopes": link["scopes"]})
    if ttl_days is not None and ttl_days <= 0:
        raise BadRequest("ttl_days must be positive.")
    plaintext = new_token()
    row = await db.fetchrow(
        f"""
        INSERT INTO link_tokens (tenant_id, link_id, name, token_hash, token_hint, scopes, expires_at, created_by)
        VALUES ($1, $2, $3, $4, $5, $6, now() + make_interval(days => $7::int), $8)  -- NULL ttl = no expiry
        RETURNING {_TOKEN_COLUMNS}
        """,
        tenant_id,
        link_id,
        (name.strip() or "token")[:200],
        hash_token(plaintext),
        plaintext[-4:],
        token_scopes,
        ttl_days,
        created_by,
    )
    assert row is not None
    return row, plaintext


async def list_tokens(tenant_id: UUID, link_id: UUID) -> list[dict]:
    return await db.fetch(
        f"SELECT {_TOKEN_COLUMNS} FROM link_tokens WHERE tenant_id = $1 AND link_id = $2 ORDER BY created_at, id",
        tenant_id,
        link_id,
    )


async def verify_token(link_public_id: str, plaintext: str) -> LinkContext | None:
    """Check a bearer token presented at `/mcp/l/{link_public_id}`.

    Returns the link's context, or None for anything that does not check out: unknown, malformed,
    expired or revoked token, a token of another link, or a link that is disabled or revoked.
    A successful check bumps the token's `last_used_at` and the link's `last_seen_at`, and moves a
    `pending` link to `active`.
    """
    if (
        not isinstance(plaintext, str)
        or not plaintext.startswith(TOKEN_PREFIX)
        or len(plaintext) > _MAX_TOKEN_LENGTH
        or not link_public_id
    ):
        return None
    presented = hash_token(plaintext)
    row = await db.fetchrow(
        """
        SELECT t.id AS token_id, t.token_hash, t.scopes AS token_scopes,
               l.id AS link_id, l.tenant_id, l.public_id, l.kind, l.scopes AS link_scopes
        FROM link_tokens t
        JOIN agent_links l ON l.tenant_id = t.tenant_id AND l.id = t.link_id
        WHERE t.token_hash = $1
          AND t.revoked_at IS NULL
          AND (t.expires_at IS NULL OR t.expires_at > now())
          AND l.status IN ('pending', 'active')
        """,
        presented,
    )
    if row is None:
        return None
    # Constant-time comparisons on top of the indexed lookup.
    if not hmac.compare_digest(row["token_hash"], presented):
        return None
    if not hmac.compare_digest(row["public_id"].encode(), link_public_id.encode()):
        return None
    await db.execute(
        """
        WITH used AS (
            UPDATE link_tokens SET last_used_at = now()
            WHERE tenant_id = $3 AND id = $1 AND link_id = $2 AND revoked_at IS NULL
        )
        UPDATE agent_links
        SET last_seen_at = now(), status = CASE WHEN status = 'pending' THEN 'active' ELSE status END
        WHERE tenant_id = $3 AND id = $2
        """,
        row["token_id"],
        row["link_id"],
        row["tenant_id"],
    )
    link_scopes = frozenset(row["link_scopes"] or ())
    token_scopes = row["token_scopes"]
    return LinkContext(
        tenant_id=row["tenant_id"],
        link_id=row["link_id"],
        public_id=row["public_id"],
        kind=row["kind"],
        scopes=link_scopes if token_scopes is None else link_scopes & frozenset(token_scopes),
        token_id=row["token_id"],
    )


async def revoke_token(tenant_id: UUID, token_id: UUID) -> None:
    """Revoke a token of this tenant. Revoking twice is fine; an unknown id raises `NotFound`."""
    found = await db.fetchval(
        """
        UPDATE link_tokens SET revoked_at = coalesce(revoked_at, now())
        WHERE tenant_id = $1 AND id = $2
        RETURNING id
        """,
        tenant_id,
        token_id,
    )
    if found is None:
        raise NotFound("Token not found.")
