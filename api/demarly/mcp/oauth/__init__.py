"""OAuth 2.1 for the MCP endpoint, so claude.ai custom connectors, ChatGPT and other MCP clients
that cannot take a pasted token can connect to a link. See docs/build/OAUTH.md.

`main.py` imports this package (extension name `oauth`), includes `router` at the app root and
calls `setup(app)`, which plugs the access-token resolver and the RFC 9728 challenge parameter into
`demarly.mcp.identity` and adds the CORS layer for the public endpoints.
"""

from __future__ import annotations

from fastapi import FastAPI
from starlette.requests import Request

from demarly.jobs import recurring
from demarly.mcp import identity
from demarly.mcp.oauth import service
from demarly.mcp.oauth.common import resource_metadata_url
from demarly.mcp.oauth.http import PublicCorsMiddleware
from demarly.mcp.oauth.routes import router

__all__ = ["router", "setup"]


def challenge_params(request: Request, link_public_id: str) -> dict[str, str]:
    """RFC 9728 §5.1. Built from PUBLIC_API_URL only, so it never depends on whether the link exists."""
    return {"resource_metadata": resource_metadata_url(link_public_id)}


def register_identity_hooks() -> None:
    """Idempotent (identity ignores a hook registered twice)."""
    identity.register_link_resolver(service.resolve_access_token)
    identity.register_challenge_params(challenge_params)


def setup(app: FastAPI) -> None:
    register_identity_hooks()
    if not getattr(app.state, "oauth_cors_installed", False):
        app.add_middleware(PublicCorsMiddleware)
        app.state.oauth_cors_installed = True


@recurring("oauth.sweep", every=3600)
async def sweep() -> None:
    await service.sweep_expired()
