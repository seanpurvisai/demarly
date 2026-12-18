"""Who is calling the MCP endpoint: request -> `LinkContext`.

This is the seam the OAuth package (`demarly.mcp.oauth`, wave 2) extends without editing the
transport:

    from demarly.mcp import identity

    async def resolve_oauth(request, link_public_id, token):      # -> LinkContext | None
        grant = await find_grant_by_access_token(token)            # your table, hashed
        if grant is None or grant.link_public_id != link_public_id:
            return None
        await links.touch_link(grant.tenant_id, grant.link_id)     # keeps "Verify connection" working
        return links.link_context(link_row, scopes=grant.scopes)

    identity.register_link_resolver(resolve_oauth)
    identity.register_challenge_params(
        lambda request, link_id: {"resource_metadata": f"{base}/.well-known/oauth-protected-resource/mcp/l/{link_id}"}
    )

Resolvers run in registration order after the built-in bearer-token resolver; the first one that
returns a context wins. A resolver returns None for anything it does not recognise and must not
raise for bad credentials. Challenge hooks add parameters to the `WWW-Authenticate: Bearer` header
of every 401. Neither may reveal whether the link id exists.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping

from starlette.requests import Request

from demarly.core import links
from demarly.core.links import LinkContext

LinkResolver = Callable[[Request, str, str], Awaitable[LinkContext | None]]
"""`(request, link_public_id, bearer_token) -> LinkContext | None`."""

ChallengeHook = Callable[[Request, str], Mapping[str, str]]
"""`(request, link_public_id) -> extra WWW-Authenticate parameters`."""

REALM = "demarly"

_RESOLVERS: list[LinkResolver] = []
_CHALLENGE_HOOKS: list[ChallengeHook] = []


async def resolve_bearer_token(request: Request, link_public_id: str, token: str) -> LinkContext | None:
    """Built-in: a Demarly link token (`dml_...`). `verify_token` also bumps `last_seen_at` and moves
    a pending link to active."""
    return await links.verify_token(link_public_id, token)


def register_link_resolver(resolver: LinkResolver) -> None:
    if resolver not in _RESOLVERS:
        _RESOLVERS.append(resolver)


def register_challenge_params(hook: ChallengeHook) -> None:
    if hook not in _CHALLENGE_HOOKS:
        _CHALLENGE_HOOKS.append(hook)


def bearer_token(request: Request) -> str | None:
    """The token from `Authorization: Bearer <token>`, or None."""
    headers = request.headers.getlist("authorization")
    if len(headers) != 1 or len(headers[0]) > 4096 or not headers[0].isascii():
        return None
    header = headers[0]
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer":
        return None
    value = value.strip()
    return value or None


async def resolve_link(request: Request, link_public_id: str) -> LinkContext | None:
    """The verified link behind this request, or None. Identity comes only from the credential."""
    token = bearer_token(request)
    if token is None:
        return None
    for resolver in (resolve_bearer_token, *_RESOLVERS):
        context = await resolver(request, link_public_id, token)
        if context is not None:
            return context
    return None


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def www_authenticate(request: Request, link_public_id: str, *, token_presented: bool) -> str:
    """RFC 6750 challenge. `error` only when a credential was presented (RFC 6750 §3.1)."""
    params: dict[str, str] = {"realm": REALM}
    for hook in _CHALLENGE_HOOKS:
        params.update(hook(request, link_public_id))
    if token_presented:
        params["error"] = "invalid_token"
        params["error_description"] = "The token is missing, expired, revoked or not valid for this link."
    return "Bearer " + ", ".join(f"{key}={_quote(value)}" for key, value in params.items())
