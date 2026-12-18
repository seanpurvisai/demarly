"""The authorization server: authorization requests, consent decisions, codes, tokens, revocation,
and the resource-server check the MCP endpoint runs on every OAuth-authenticated request.

One `oauth_grants` row per approved authorization:

    approve on the consent page   -> status pending, code_hash, code_expires_at (90 s)
    POST /oauth/token (code)      -> status active, code_used_at, access + refresh token hashes
    POST /oauth/token (refresh)   -> new access + refresh hashes; the old refresh hash is retired
    revoke (user, client, reuse)  -> status revoked

Reusing a code or a retired refresh token revokes the grant (RFC 9700 §4.14, §2.2.2). Tenant and
link come from the link named by the `resource` indicator at authorization time and are copied onto
every row after that; no later request can move a grant to another tenant or link.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from starlette.requests import Request

from demarly import db
from demarly.activity import log_activity
from demarly.auth import Principal
from demarly.core import links, services
from demarly.core.links import SCOPES, LinkContext
from demarly.errors import ApiError, BadRequest, NotFound
from demarly.mcp.oauth import clients
from demarly.mcp.oauth.common import (
    ACCESS_PREFIX,
    CODE_PREFIX,
    REFRESH_PREFIX,
    REQUEST_PREFIX,
    OAuthError,
    hash_secret,
    link_id_from_resource,
    looks_like,
    new_secret,
    now,
    pkce_matches,
    resource_url,
    same,
    valid_challenge,
    with_query,
)
from demarly.mcp.oauth.settings import get_oauth_settings, issuer, web_url

logger = logging.getLogger("demarly.oauth")

AGENTS_FOR_LINK = "demarly.features.agents.service.agents_for_link"
RECORD_CONSENT_REJECTION = "demarly.features.agents.connect_service.record_consent_rejection"
USABLE_LINK_STATUSES = ("pending", "active")
MAX_STATE_LENGTH = 2048

_LINK_FIELDS = (
    "l.id AS link_id, l.tenant_id, l.public_id, l.kind, l.label, l.status AS link_status, l.scopes AS link_scopes"
)


class RequestGone(ApiError):
    status_code = 410
    code = "request_expired"


@dataclass(frozen=True)
class OAuthLinkContext(LinkContext):
    grant_id: UUID


def grant_id_of(link: LinkContext) -> UUID | None:
    return link.grant_id if isinstance(link, OAuthLinkContext) else None


def _scope_string(scopes: list[str] | frozenset[str]) -> str:
    return " ".join(sorted(scopes))


def _ordered_scopes(scopes: Any) -> list[str]:
    return sorted(set(scopes or ()))


# --------------------------------------------------------------------------------------------
# Authorization endpoint
# --------------------------------------------------------------------------------------------


class AuthorizeRedirect(Exception):
    """Where to send the browser: the client (with an error) or the consent / error page."""

    def __init__(self, location: str):
        super().__init__(location)
        self.location = location


def error_page(code: str) -> str:
    """Problems that must not be sent to the client's redirect URI (unknown client, bad redirect
    URI) are shown on the web app instead, so the endpoint can never be used as an open redirect."""
    return with_query(f"{web_url()}/oauth/authorize", {"error": code})


def client_error_redirect(redirect_uri: str, error: str, description: str, state: str | None) -> str:
    return with_query(redirect_uri, {"error": error, "error_description": description, "state": state, "iss": issuer()})


async def start_authorization(params: dict[str, list[str]]) -> str:
    """Validate an authorization request (RFC 6749 §4.1.1 + PKCE + RFC 8707), store it, and return
    the consent page URL. Every parameter is kept server-side; the browser only carries the id."""

    def single(name: str) -> str | None:
        values = params.get(name) or []
        return values[0] if len(values) == 1 else (None if not values else "\x00dup")

    client_id = single("client_id")
    if not client_id or client_id == "\x00dup":
        return error_page("invalid_request")
    client = await clients.get_client(client_id, allow_fetch=True)
    if client is None:
        return error_page("invalid_client")
    redirect_uri = single("redirect_uri")
    if (
        not redirect_uri or redirect_uri == "\x00dup" or redirect_uri not in (client["redirect_uris"] or [])
        or clients.redirect_uri_problem(redirect_uri)
    ):
        return error_page("invalid_redirect_uri")

    # From here on errors go back to the client, which can show them to its user.
    state = single("state")
    if state == "\x00dup" or (state is not None and len(state) > MAX_STATE_LENGTH):
        return client_error_redirect(redirect_uri, "invalid_request", "state is repeated or too long.", None)

    def fail(error: str, description: str) -> str:
        return client_error_redirect(redirect_uri, error, description, state)

    for name in ("response_type", "code_challenge", "code_challenge_method", "scope", "resource"):
        if single(name) == "\x00dup":
            return fail("invalid_request" if name != "resource" else "invalid_target", f"{name} is repeated.")
    if single("response_type") != "code":
        return fail("unsupported_response_type", "Only response_type=code is supported.")
    challenge = single("code_challenge")
    if not challenge:
        return fail("invalid_request", "PKCE is required: send code_challenge with code_challenge_method=S256.")
    if single("code_challenge_method") != "S256":
        return fail("invalid_request", "code_challenge_method must be S256.")
    if not valid_challenge(challenge):
        return fail("invalid_request", "code_challenge is not a valid S256 challenge.")

    resource = single("resource")
    link_public_id = link_id_from_resource(resource)
    if link_public_id is None:
        return fail("invalid_target", "resource must be the MCP URL of a Demarly link.")
    link = await db.fetchrow(
        "SELECT id, tenant_id, public_id, scopes, status FROM agent_links WHERE public_id = $1",
        link_public_id,
    )
    if link is None or link["status"] not in USABLE_LINK_STATUSES:
        return fail("invalid_target", "This Demarly link does not exist or is not active.")

    link_scopes = set(link["scopes"] or ())
    scope_param = single("scope")
    # Some MCP clients send only OIDC hints. Never expand an explicit Demarly scope
    # request with wizard defaults, or turn a misspelt permission into full link access.
    requested = set((scope_param or "").split()) - {"openid", "offline_access", "profile", "email"}
    if requested - set(SCOPES):
        return fail("invalid_scope", "The request contains an unknown scope.")
    if requested:
        available = requested & link_scopes
        if not available:
            return fail("invalid_scope", "None of the requested scopes are available on this link.")
        scopes = sorted(available)
    else:
        scopes = sorted(link_scopes)

    public_id = new_secret(REQUEST_PREFIX)
    await db.execute(
        """
        INSERT INTO oauth_requests (tenant_id, link_id, public_id, client_id, redirect_uri, state, scopes,
                                    resource, code_challenge, code_challenge_method, expires_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'S256', $10)
        """,
        link["tenant_id"],
        link["id"],
        public_id,
        client["id"],
        redirect_uri,
        state,
        scopes,
        resource_url(link["public_id"]),
        challenge,
        now() + timedelta(seconds=get_oauth_settings().oauth_request_ttl_seconds),
    )
    return with_query(f"{web_url()}/oauth/authorize", {"request": public_id})


# --------------------------------------------------------------------------------------------
# Consent page API (principal-authenticated)
# --------------------------------------------------------------------------------------------

_REQUEST_SQL = """
    SELECT r.id, r.tenant_id, r.public_id, r.redirect_uri, r.state, r.scopes, r.resource, r.code_challenge,
           r.expires_at, r.decided_at, r.decision,
           c.id AS client_pk, c.client_id, c.client_name, c.client_uri, c.metadata AS client_metadata,
           l.id AS link_id, l.public_id AS link_public_id, l.label AS link_label, l.kind AS link_kind,
           l.status AS link_status, l.scopes AS link_scopes, l.config AS link_config
    FROM oauth_requests r
    JOIN oauth_clients c ON c.id = r.client_id
    JOIN agent_links l ON l.tenant_id = r.tenant_id AND l.id = r.link_id
    WHERE r.tenant_id = $1 AND r.public_id = $2
"""


def _usable_request(row: dict | None) -> dict:
    if row is None:
        raise NotFound("This authorization request does not exist.", code="request_not_found")
    if row["decided_at"] is not None:
        raise RequestGone("This authorization request was already answered. Start again from the app.")
    if row["expires_at"] <= now():
        raise RequestGone("This authorization request has expired. Start again from the app.")
    if row["link_status"] not in USABLE_LINK_STATUSES:
        raise RequestGone("The link this request is for is no longer active.", code="link_inactive")
    return row


async def _agents_behind(tenant_id: UUID, link_id: UUID) -> list[dict[str, Any]]:
    if not services.available(AGENTS_FOR_LINK):
        return []
    try:
        rows = await services.call(AGENTS_FOR_LINK, tenant_id, link_id)
    except Exception:
        logger.exception("agents_for_link failed while showing a consent request")
        return []
    out = []
    for row in rows:
        data = row if isinstance(row, dict) else row.model_dump()
        out.append({k: data.get(k) for k in ("public_id", "name", "title")})
    return out


def _consent_options(row: dict) -> set[str]:
    # The connect wizard can offer additional reads for explicit approval. Never add
    # writes or delegation, or silently grant these extras when no choices are sent.
    defaults = set((row["link_config"] or {}).get("connect_default_scopes") or ())
    optional = defaults & {"kb:read", "connectors:read"}
    return (set(row["scopes"]) | optional) & set(row["link_scopes"] or ())


async def get_request_view(principal: Principal, public_id: str) -> dict[str, Any]:
    row = _usable_request(await db.fetchrow(_REQUEST_SQL, principal.tenant_id, public_id))
    client = {
        "client_id": row["client_id"],
        "client_name": row["client_name"],
        "client_uri": row["client_uri"],
        "metadata": row["client_metadata"],
    }
    link_scopes = set(row["link_scopes"] or ())
    return {
        "id": row["public_id"],
        "client": clients.client_display(client),
        "redirect_host": urlsplit(row["redirect_uri"]).hostname or urlsplit(row["redirect_uri"]).scheme,
        "redirect_uri": row["redirect_uri"],
        "link": {
            "id": row["link_public_id"],
            "label": row["link_label"],
            "kind": row["link_kind"],
            "status": row["link_status"],
            "mcp_url": resource_url(row["link_public_id"]),
            "agents": await _agents_behind(principal.tenant_id, row["link_id"]),
        },
        "scopes": sorted(_consent_options(row)),
        "requested_scopes": sorted(set(row["scopes"]) & link_scopes),
        "expires_at": row["expires_at"],
    }


async def decide(principal: Principal, public_id: str, *, approve: bool, scopes: list[str] | None) -> dict[str, Any]:
    """Record the user's answer (once) and return where to send the browser."""
    async with db.transaction():
        row = _usable_request(await db.fetchrow(_REQUEST_SQL + " FOR UPDATE OF r", principal.tenant_id, public_id))
        requested = set(row["scopes"]) & set(row["link_scopes"] or ())
        if approve:
            chosen = requested if scopes is None else set(links.normalize_scopes(scopes))
            extra = sorted(chosen - _consent_options(row))
            if extra:
                raise BadRequest(
                    f"These scopes were not requested: {', '.join(extra)}.", details={"requested": sorted(requested)}
                )
        await db.execute(
            "UPDATE oauth_requests SET decided_at = now(), decision = $3, decided_by = $4 "
            "WHERE tenant_id = $1 AND id = $2",
            principal.tenant_id,
            row["id"],
            "approved" if approve else "denied",
            principal.user_id,
        )
        if not approve:
            if services.available(RECORD_CONSENT_REJECTION):
                await services.call(RECORD_CONSENT_REJECTION, principal.tenant_id, row["link_id"])
            await log_activity(
                principal.tenant_id,
                actor_type="user",
                actor_id=principal.user_id,
                action="oauth.consent_denied",
                entity_type="link",
                entity_id=row["link_id"],
                details={"client": row["client_name"] or row["client_id"]},
            )
            location = client_error_redirect(
                row["redirect_uri"], "access_denied", "The user denied access.", row["state"]
            )
            return {"approved": False, "redirect_url": location}

        code = new_secret(CODE_PREFIX)
        grant_id = await db.fetchval(
            """
            INSERT INTO oauth_grants (tenant_id, link_id, client_id, user_id, status, scopes, resource, redirect_uri,
                                      code_hash, code_challenge, code_challenge_method, code_expires_at)
            VALUES ($1, $2, $3, $4, 'pending', $5, $6, $7, $8, $9, 'S256', $10)
            RETURNING id
            """,
            principal.tenant_id,
            row["link_id"],
            row["client_pk"],
            principal.user_id,
            sorted(chosen),
            row["resource"],
            row["redirect_uri"],
            hash_secret(code),
            row["code_challenge"],
            now() + timedelta(seconds=get_oauth_settings().oauth_code_ttl_seconds),
        )
        await db.execute(
            "UPDATE oauth_requests SET grant_id = $3 WHERE tenant_id = $1 AND id = $2",
            principal.tenant_id,
            row["id"],
            grant_id,
        )
        await log_activity(
            principal.tenant_id,
            actor_type="user",
            actor_id=principal.user_id,
            action="oauth.grant_created",
            entity_type="oauth_grant",
            entity_id=grant_id,
            details={
                "link_id": str(row["link_id"]),
                "client": row["client_name"] or row["client_id"],
                "scopes": sorted(chosen),
            },
        )
    location = with_query(row["redirect_uri"], {"code": code, "state": row["state"], "iss": issuer()})
    return {"approved": True, "redirect_url": location}


# --------------------------------------------------------------------------------------------
# Token endpoint
# --------------------------------------------------------------------------------------------

_GRANT_SQL = f"""
    SELECT g.id, g.tenant_id, g.client_id AS client_pk, g.status, g.scopes, g.resource, g.redirect_uri,
           g.code_hash, g.code_challenge, g.code_expires_at, g.code_used_at,
           g.access_token_hash, g.access_expires_at, g.refresh_token_hash, g.refresh_expires_at, {_LINK_FIELDS}
    FROM oauth_grants g
    JOIN agent_links l ON l.tenant_id = g.tenant_id AND l.id = g.link_id
"""


def _resource_mismatch(given: str | None, grant: dict) -> bool:
    if given is None:
        return False
    return link_id_from_resource(given) != link_id_from_resource(grant["resource"])


async def revoke_grant_row(
    tenant_id: UUID,
    grant_id: UUID,
    *,
    reason: str,
    actor_type: str = "system",
    actor_id: UUID | None = None,
) -> bool:
    """Revoke one grant (idempotent). Returns True when it changed."""
    changed = await db.execute_count(
        """
        UPDATE oauth_grants SET status = 'revoked', revoked_at = now(), revoked_reason = $3, updated_at = now()
        WHERE tenant_id = $1 AND id = $2 AND status <> 'revoked'
        """,
        tenant_id,
        grant_id,
        reason,
    )
    if changed:
        await log_activity(
            tenant_id,
            actor_type=actor_type,
            actor_id=actor_id,
            action="oauth.grant_revoked",
            entity_type="oauth_grant",
            entity_id=grant_id,
            details={"reason": reason},
        )
    return bool(changed)


async def _issue_tokens(grant: dict, *, retire_refresh: str | None = None) -> dict[str, Any]:
    settings = get_oauth_settings()
    access = new_secret(ACCESS_PREFIX)
    refresh = new_secret(REFRESH_PREFIX)
    issued_at = now()
    if retire_refresh is not None:
        await db.execute(
            "INSERT INTO oauth_retired_tokens (token_hash, tenant_id, grant_id) VALUES ($1, $2, $3) "
            "ON CONFLICT (token_hash) DO NOTHING",
            retire_refresh,
            grant["tenant_id"],
            grant["id"],
        )
    await db.execute(
        """
        UPDATE oauth_grants SET status = 'active', access_token_hash = $3, access_expires_at = $4,
               refresh_token_hash = $5, refresh_expires_at = $6, prev_refresh_token_hash = $7,
               code_used_at = coalesce(code_used_at, $8), updated_at = now()
        WHERE tenant_id = $1 AND id = $2
        """,
        grant["tenant_id"],
        grant["id"],
        hash_secret(access),
        issued_at + timedelta(seconds=settings.oauth_access_ttl_seconds),
        hash_secret(refresh),
        issued_at + timedelta(days=settings.oauth_refresh_ttl_days),
        retire_refresh,
        issued_at,
    )
    effective = set(grant["scopes"]) & set(grant["link_scopes"] or ())
    return {
        "access_token": access,
        "token_type": "Bearer",
        "expires_in": settings.oauth_access_ttl_seconds,
        "refresh_token": refresh,
        "scope": _scope_string(effective),
    }


async def exchange_code(client: dict, form: dict[str, str]) -> dict[str, Any]:
    code = form.get("code")
    if not looks_like(code, CODE_PREFIX):
        raise OAuthError("invalid_grant", "The authorization code is invalid.")
    reused: dict | None = None
    async with db.transaction():
        grant = await db.fetchrow(_GRANT_SQL + " WHERE g.code_hash = $1 FOR UPDATE OF g", hash_secret(code))
        if grant is None or not same(grant["code_hash"], hash_secret(code)):
            raise OAuthError("invalid_grant", "The authorization code is invalid.")
        if grant["client_pk"] != client["id"]:
            raise OAuthError("invalid_grant", "The authorization code was issued to another client.")
        if grant["code_used_at"] is not None or grant["status"] != "pending":
            if grant["status"] != "revoked":
                reused = grant
                await revoke_grant_row(grant["tenant_id"], grant["id"], reason="code_reuse")
        elif grant["code_expires_at"] is None or grant["code_expires_at"] <= now():
            raise OAuthError("invalid_grant", "The authorization code has expired.")
        elif form.get("redirect_uri") != grant["redirect_uri"]:
            raise OAuthError("invalid_grant", "redirect_uri does not match the authorization request.")
        elif not pkce_matches(form.get("code_verifier"), grant["code_challenge"]):
            raise OAuthError("invalid_grant", "PKCE verification failed.")
        elif _resource_mismatch(form.get("resource"), grant):
            raise OAuthError("invalid_target", "resource does not match the authorization request.")
        elif grant["link_status"] not in USABLE_LINK_STATUSES:
            raise OAuthError("invalid_grant", "The Demarly link is no longer active.")
        else:
            return await _issue_tokens(grant)
    if reused is not None:
        logger.warning("Authorization code reused; grant %s revoked", reused["id"])
    raise OAuthError("invalid_grant", "The authorization code was already used.")


async def refresh(client: dict, form: dict[str, str]) -> dict[str, Any]:
    token = form.get("refresh_token")
    if not looks_like(token, REFRESH_PREFIX):
        raise OAuthError("invalid_grant", "The refresh token is invalid.")
    presented = hash_secret(token)
    reused_grant: UUID | None = None
    async with db.transaction():
        grant = await db.fetchrow(_GRANT_SQL + " WHERE g.refresh_token_hash = $1 FOR UPDATE OF g", presented)
        if grant is None:
            retired = await db.fetchrow(
                """
                SELECT t.tenant_id, t.grant_id FROM oauth_retired_tokens t
                JOIN oauth_grants g ON g.tenant_id = t.tenant_id AND g.id = t.grant_id
                WHERE t.token_hash = $1 AND g.client_id = $2
                """,
                presented,
                client["id"],
            )
            if retired is None:
                raise OAuthError("invalid_grant", "The refresh token is invalid.")
            reused_grant = retired["grant_id"]
            await revoke_grant_row(retired["tenant_id"], retired["grant_id"], reason="refresh_reuse")
        else:
            if not same(grant["refresh_token_hash"], presented) or grant["client_pk"] != client["id"]:
                raise OAuthError("invalid_grant", "The refresh token is invalid.")
            if grant["status"] != "active":
                raise OAuthError("invalid_grant", "This authorization was revoked.")
            if grant["refresh_expires_at"] is None or grant["refresh_expires_at"] <= now():
                raise OAuthError("invalid_grant", "The refresh token has expired.")
            if grant["link_status"] not in USABLE_LINK_STATUSES:
                raise OAuthError("invalid_grant", "The Demarly link is no longer active.")
            if _resource_mismatch(form.get("resource"), grant):
                raise OAuthError("invalid_target", "resource does not match this authorization.")
            asked = [s for s in (form.get("scope") or "").split() if s]
            if asked and not set(asked) <= set(grant["scopes"]):
                raise OAuthError("invalid_scope", "A refresh cannot add scopes to an authorization.")
            return await _issue_tokens(grant, retire_refresh=presented)
    logger.warning("Rotated refresh token reused; grant %s revoked", reused_grant)
    raise OAuthError("invalid_grant", "The refresh token was already used.")


async def revoke_token(client: dict, token: str | None) -> None:
    """RFC 7009: revoke the grant behind an access or refresh token of this client. Unknown tokens
    and tokens of other clients are ignored (the response is the same)."""
    if not token or len(token) > 200:
        return
    presented = hash_secret(token)
    grant = await db.fetchrow(
        """
        SELECT g.id, g.tenant_id FROM oauth_grants g
        WHERE g.client_id = $2 AND (g.access_token_hash = $1 OR g.refresh_token_hash = $1)
        UNION ALL
        SELECT g.id, g.tenant_id FROM oauth_retired_tokens t
        JOIN oauth_grants g ON g.tenant_id = t.tenant_id AND g.id = t.grant_id
        WHERE t.token_hash = $1 AND g.client_id = $2
        LIMIT 1
        """,
        presented,
        client["id"],
    )
    if grant is not None:
        await revoke_grant_row(grant["tenant_id"], grant["id"], reason="client")


# --------------------------------------------------------------------------------------------
# Resource server: the MCP endpoint's resolver
# --------------------------------------------------------------------------------------------


async def resolve_access_token(request: Request, link_public_id: str, token: str) -> LinkContext | None:
    """`identity.register_link_resolver` hook. An OAuth access token is accepted only on the link
    it was issued for (its audience), while the grant is active and unexpired and the link is
    usable. Scopes are the grant's scopes intersected with the link's current scopes."""
    if not looks_like(token, ACCESS_PREFIX) or not link_public_id:
        return None
    presented = hash_secret(token)
    grant = await db.fetchrow(
        """
        SELECT g.id, g.access_token_hash, g.scopes, g.resource,
               l.id AS link_id, l.tenant_id, l.public_id, l.kind, l.auth_mode, l.scopes AS link_scopes
        FROM oauth_grants g
        JOIN agent_links l ON l.tenant_id = g.tenant_id AND l.id = g.link_id
        WHERE g.access_token_hash = $1 AND g.status = 'active' AND g.access_expires_at > $2
          AND l.status IN ('pending', 'active')
        """,
        presented,
        now(),
    )
    if grant is None or not same(grant["access_token_hash"], presented):
        return None
    if not same(grant["public_id"], link_public_id) or link_id_from_resource(grant["resource"]) != link_public_id:
        return None
    await db.execute(
        "UPDATE oauth_grants SET last_used_at = now() WHERE tenant_id = $1 AND id = $2",
        grant["tenant_id"],
        grant["id"],
    )
    await links.touch_link(grant["tenant_id"], grant["link_id"])
    if grant["auth_mode"] == "oauth":
        request.state.demarly_oauth_grant_id = grant["id"]
    link_row = {
        "id": grant["link_id"],
        "tenant_id": grant["tenant_id"],
        "public_id": grant["public_id"],
        "kind": grant["kind"],
        "scopes": grant["link_scopes"],
    }
    resolved = links.link_context(link_row, scopes=grant["scopes"])
    return OAuthLinkContext(**vars(resolved), grant_id=grant["id"])


# --------------------------------------------------------------------------------------------
# Management (Settings UI)
# --------------------------------------------------------------------------------------------


def _grant_view(row: dict) -> dict[str, Any]:
    return {
        "id": row["id"],
        "link_id": row["link_id"],
        "client": clients.client_display(row),
        "scopes": _ordered_scopes(row["scopes"]),
        "status": row["status"],
        "created_at": row["created_at"],
        "last_used_at": row["last_used_at"],
        "revoked_at": row["revoked_at"],
        "revoked_reason": row["revoked_reason"],
    }


_GRANT_LIST_SQL = """
    SELECT g.id, g.link_id, g.scopes, g.status, g.created_at, g.last_used_at, g.revoked_at, g.revoked_reason,
           c.client_id, c.client_name, c.client_uri, c.metadata
    FROM oauth_grants g JOIN oauth_clients c ON c.id = g.client_id
"""


async def list_grants(tenant_id: UUID, link_id: UUID, *, include_revoked: bool = False) -> list[dict[str, Any]]:
    if await links.get_link(tenant_id, link_id) is None:
        raise NotFound("Link not found.")
    rows = await db.fetch(
        _GRANT_LIST_SQL
        + """
        WHERE g.tenant_id = $1 AND g.link_id = $2
          AND (g.status = 'active' OR ($3 AND g.status = 'revoked' AND g.code_used_at IS NOT NULL))
        ORDER BY g.created_at DESC, g.id
        """,
        tenant_id,
        link_id,
        include_revoked,
    )
    return [_grant_view(r) for r in rows]


async def revoke_grant(principal: Principal, grant_id: UUID) -> dict[str, Any]:
    exists = await db.fetchval(
        "SELECT 1 FROM oauth_grants WHERE tenant_id = $1 AND id = $2", principal.tenant_id, grant_id
    )
    if exists is None:
        raise NotFound("Authorization not found.")
    await revoke_grant_row(principal.tenant_id, grant_id, reason="user", actor_type="user", actor_id=principal.user_id)
    row = await db.fetchrow(_GRANT_LIST_SQL + " WHERE g.tenant_id = $1 AND g.id = $2", principal.tenant_id, grant_id)
    assert row is not None
    return _grant_view(row)


async def sweep_expired() -> int:
    """Delete stale authorization requests and never-exchanged codes (older than a day)."""
    cutoff = now() - timedelta(days=1)
    removed = await db.execute_count("DELETE FROM oauth_requests WHERE expires_at < $1", cutoff)
    removed += await db.execute_count(
        "DELETE FROM oauth_grants WHERE status = 'pending' AND code_expires_at < $1", cutoff
    )
    return removed
