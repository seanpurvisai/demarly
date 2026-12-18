"""Routes of the OAuth package. All are mounted at the app root (`main.py` includes `router` of
`demarly.mcp.oauth` without a prefix), so the management API spells out its `/api/oauth` prefix.

Public (no Demarly session; called by MCP clients and browsers):
    GET  /.well-known/oauth-protected-resource/mcp/l/{link}     RFC 9728 metadata for one link
    GET  /mcp/l/{link}/.well-known/oauth-protected-resource      same document (suffix form some clients try)
    GET  /.well-known/oauth-authorization-server[/{issuer path}] RFC 8414 metadata
    POST /oauth/register                                         RFC 7591 dynamic client registration
    GET  /oauth/authorize                                        code + PKCE; sends the browser to the consent page
    POST /oauth/token                                            authorization_code and refresh_token grants
    POST /oauth/revoke                                           RFC 7009

Principal-authenticated (the web app):
    GET    /api/oauth/requests/{request_id}                      what the consent page shows
    POST   /api/oauth/requests/{request_id}/decision             {approve, scopes?} -> {approved, redirect_url}
    GET    /api/oauth/links/{link_id}/grants?include_revoked=    grants of one link
    DELETE /api/oauth/grants/{grant_id}                          revoke one grant
"""

from __future__ import annotations

import json
import logging
from typing import Any
from urllib.parse import parse_qs
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from demarly.auth import Principal, current_principal
from demarly.client_ip import client_ip
from demarly.core.links import SCOPES
from demarly.errors import NotFound
from demarly.mcp.oauth import clients, service
from demarly.mcp.oauth.common import (
    OAuthError,
    base_path,
    endpoint,
    link_id_from_metadata_path,
    resource_url,
    valid_link_id,
)
from demarly.mcp.oauth.http import MAX_FORM_BYTES, WindowLimiter, parse_form
from demarly.mcp.oauth.settings import get_oauth_settings, issuer

logger = logging.getLogger("demarly.oauth")

router = APIRouter(tags=["oauth"])

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
METADATA_CACHE = {"Cache-Control": "public, max-age=300"}

_limiters: dict[str, WindowLimiter] = {}


def _limiter(name: str) -> WindowLimiter:
    settings = get_oauth_settings()
    limit = settings.oauth_register_per_hour if name == "register" else settings.oauth_authorize_per_hour
    current = _limiters.get(name)
    if current is None or current.limit != limit:
        current = _limiters[name] = WindowLimiter(limit)
    return current


def reset_rate_limits() -> None:
    _limiters.clear()


def _oauth_error(exc: OAuthError, *, extra_headers: dict[str, str] | None = None) -> JSONResponse:
    headers = {**NO_STORE, **exc.headers, **(extra_headers or {})}
    return JSONResponse(exc.body(), status_code=exc.status_code, headers=headers)


# --------------------------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------------------------


def authorization_server_metadata() -> dict[str, Any]:
    methods = list(clients.AUTH_METHODS)
    return {
        "issuer": issuer(),
        "authorization_endpoint": endpoint("/oauth/authorize"),
        "token_endpoint": endpoint("/oauth/token"),
        "registration_endpoint": endpoint("/oauth/register"),
        "revocation_endpoint": endpoint("/oauth/revoke"),
        "scopes_supported": sorted(SCOPES),
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_methods_supported": methods,
        "revocation_endpoint_auth_methods_supported": methods,
        "code_challenge_methods_supported": ["S256"],
        "client_id_metadata_document_supported": get_oauth_settings().oauth_cimd_enabled,
        "authorization_response_iss_parameter_supported": True,
    }


def protected_resource_metadata(link_public_id: str) -> dict[str, Any]:
    """The same document for every well-formed link id, so it never reveals whether a link exists.
    Scopes are the full vocabulary; the authorization endpoint narrows them to the link's."""
    return {
        "resource": resource_url(link_public_id),
        "authorization_servers": [issuer()],
        "scopes_supported": sorted(SCOPES),
        "bearer_methods_supported": ["header"],
        "resource_name": "Demarly",
    }


@router.get("/.well-known/oauth-protected-resource", include_in_schema=False)
async def protected_resource_root() -> JSONResponse:
    """Every link is its own resource; the root names none (clients fall back to it last)."""
    raise NotFound("Protected resource metadata is per link: /.well-known/oauth-protected-resource/mcp/l/<link>.")


@router.get("/.well-known/oauth-protected-resource/{path:path}", include_in_schema=False)
async def protected_resource(path: str) -> JSONResponse:
    link_public_id = link_id_from_metadata_path(path)
    if link_public_id is None:
        raise NotFound("No metadata here.")
    return JSONResponse(protected_resource_metadata(link_public_id), headers=METADATA_CACHE)


@router.get("/mcp/l/{link_public_id}/.well-known/oauth-protected-resource", include_in_schema=False)
async def protected_resource_suffix(link_public_id: str) -> JSONResponse:
    if base_path() or not valid_link_id(link_public_id):
        raise NotFound("No metadata here.")
    return JSONResponse(protected_resource_metadata(link_public_id), headers=METADATA_CACHE)


@router.get("/.well-known/oauth-authorization-server", include_in_schema=False)
async def authorization_server_root() -> JSONResponse:
    if base_path():
        raise NotFound("No metadata here.")
    return JSONResponse(authorization_server_metadata(), headers=METADATA_CACHE)


@router.get("/.well-known/oauth-authorization-server/{path:path}", include_in_schema=False)
async def authorization_server_with_path(path: str) -> JSONResponse:
    if not base_path() or "/" + path.strip("/") != base_path():
        raise NotFound("No metadata here.")
    return JSONResponse(authorization_server_metadata(), headers=METADATA_CACHE)


# --------------------------------------------------------------------------------------------
# Registration, authorization, token, revocation
# --------------------------------------------------------------------------------------------


async def _bounded_body(request: Request, limit: int, code: str) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise OAuthError(code, "The request is too large.")
        body.extend(chunk)
    return bytes(body)


async def _client_form(request: Request) -> dict[str, str]:
    if len(request.headers.getlist("authorization")) > 1:
        raise OAuthError("invalid_request", "Use a single Authorization header.")
    body = await _bounded_body(request, MAX_FORM_BYTES, "invalid_request")
    return parse_form(body, request.headers.get("content-type"))


@router.post("/oauth/register", include_in_schema=False)
async def register(request: Request) -> JSONResponse:
    if not _limiter("register").allow(client_ip(request)):
        return JSONResponse(
            {"error": "slow_down", "error_description": "Too many registrations from this address."},
            status_code=429,
            headers={"Retry-After": "3600"},
        )
    try:
        body = await _bounded_body(request, clients.MAX_REGISTRATION_BYTES, "invalid_client_metadata")
        data = json.loads(body or b"null")
    except OAuthError as exc:
        return _oauth_error(exc)
    except (ValueError, RecursionError):
        return _oauth_error(OAuthError("invalid_client_metadata", "The registration request is not valid JSON."))
    try:
        info = await clients.register_client(data)
    except OAuthError as exc:
        return _oauth_error(exc)
    return JSONResponse(info, status_code=201, headers=NO_STORE)


@router.get("/oauth/authorize", include_in_schema=False)
async def authorize(request: Request) -> Response:
    if not _limiter("authorize").allow(client_ip(request)):
        return RedirectResponse(service.error_page("rate_limited"), status_code=302)
    try:
        params = parse_qs(request.url.query, keep_blank_values=False, max_num_fields=50)
    except ValueError:
        return _oauth_error(OAuthError("invalid_request", "Too many authorization parameters."))
    location = await service.start_authorization(params)
    headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
    return RedirectResponse(location, status_code=302, headers=headers)


@router.post("/oauth/token", include_in_schema=False)
async def token(request: Request) -> JSONResponse:
    try:
        form = await _client_form(request)
        grant_type = form.get("grant_type")
        if grant_type not in ("authorization_code", "refresh_token"):
            raise OAuthError("unsupported_grant_type", "grant_type must be authorization_code or refresh_token.")
        client = await clients.authenticate_client(form, request.headers.get("authorization"))
        if grant_type not in (client["grant_types"] or []):
            raise OAuthError("unauthorized_client", f"This client may not use {grant_type}.")
        if grant_type == "authorization_code":
            tokens = await service.exchange_code(client, form)
        else:
            tokens = await service.refresh(client, form)
    except OAuthError as exc:
        return _oauth_error(exc)
    return JSONResponse(tokens, headers=NO_STORE)


@router.post("/oauth/revoke", include_in_schema=False)
async def revoke(request: Request) -> Response:
    try:
        form = await _client_form(request)
        client = await clients.authenticate_client(form, request.headers.get("authorization"))
        await service.revoke_token(client, form.get("token"))
    except OAuthError as exc:
        return _oauth_error(exc)
    return Response(status_code=200, headers=NO_STORE)


# --------------------------------------------------------------------------------------------
# Consent page and management API
# --------------------------------------------------------------------------------------------


class Decision(BaseModel):
    approve: bool
    scopes: list[str] | None = Field(default=None, max_length=len(SCOPES))


def _request_id(value: str) -> str:
    if not value.startswith("oar_") or len(value) > 100:
        raise NotFound("This authorization request does not exist.", code="request_not_found")
    return value


@router.get("/api/oauth/requests/{request_id}", tags=["oauth"])
async def get_request(
    request_id: str, response: Response, principal: Principal = Depends(current_principal)
) -> dict[str, Any]:
    response.headers.update(NO_STORE)
    return await service.get_request_view(principal, _request_id(request_id))


@router.post("/api/oauth/requests/{request_id}/decision", tags=["oauth"])
async def decide(
    request_id: str, body: Decision, response: Response, principal: Principal = Depends(current_principal)
) -> dict[str, Any]:
    response.headers.update(NO_STORE)
    return await service.decide(principal, _request_id(request_id), approve=body.approve, scopes=body.scopes)


@router.get("/api/oauth/links/{link_id}/grants", tags=["oauth"])
async def link_grants(
    link_id: UUID, include_revoked: bool = False, principal: Principal = Depends(current_principal)
) -> list[dict[str, Any]]:
    return await service.list_grants(principal.tenant_id, link_id, include_revoked=include_revoked)


@router.delete("/api/oauth/grants/{grant_id}", tags=["oauth"])
async def revoke_grant(grant_id: UUID, principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    return await service.revoke_grant(principal, grant_id)
