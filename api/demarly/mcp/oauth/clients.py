"""OAuth clients: dynamic registration (RFC 7591), client ID metadata documents, and client
authentication at the token and revocation endpoints.

Clients are global (`oauth_clients.tenant_id` is NULL): they register before any workspace is
known. What a client may reach is decided per authorization, by the user, on the consent page.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import secrets
from datetime import timedelta
from ipaddress import ip_address
from typing import Any
from urllib.parse import unquote, urlsplit

import httpx

from demarly import db
from demarly.core.links import SCOPES
from demarly.mcp.oauth.common import (
    CLIENT_ID_PREFIX,
    CLIENT_SECRET_PREFIX,
    OAuthError,
    hash_secret,
    new_secret,
    now,
    same,
)
from demarly.mcp.oauth.settings import get_oauth_settings
from demarly.net import UnsafeUrlError, safe_client

logger = logging.getLogger("demarly.oauth")

AUTH_METHODS = ("none", "client_secret_post", "client_secret_basic")
GRANT_TYPES = ("authorization_code", "refresh_token")
MAX_REDIRECT_URIS = 10
MAX_URI_LENGTH = 2048
MAX_NAME_LENGTH = 200
MAX_REGISTRATION_BYTES = 16 * 1024
MAX_METADATA_DOCUMENT_BYTES = 10 * 1024
CIMD_MAX_AGE = timedelta(hours=24)
# Schemes that can never be a redirect target. Other non-http schemes are treated as RFC 8252
# private-use schemes of native apps (cursor://, com.example.app:/cb).
_FORBIDDEN_SCHEMES = {"javascript", "data", "file", "vbscript", "about", "blob", "ftp", "ws", "wss", "mailto", "tel"}

_CLIENT_COLUMNS = """
    id, client_id, client_secret_hash, client_name, redirect_uris, grant_types, response_types,
    token_endpoint_auth_method, scope, client_uri, logo_uri, metadata, created_at, updated_at
"""


def redirect_uri_problem(uri: Any) -> str | None:
    """Why a redirect URI is not acceptable, or None when it is."""
    if not isinstance(uri, str) or not uri or len(uri) > MAX_URI_LENGTH:
        return "must be a URL of at most 2048 characters"
    if "\\" in uri or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in uri):
        return "must not contain whitespace, controls or backslashes"
    try:
        parts = urlsplit(uri)
        hostname = parts.hostname
        if parts.port == 0:
            return "must name a valid port"
    except ValueError:
        return "is not a valid URL"
    scheme = parts.scheme.lower()
    if not scheme:
        return "must be an absolute URL"
    if parts.fragment or "#" in uri:
        return "must not contain a fragment"
    if parts.username is not None:
        return "must not contain credentials"
    if scheme == "https":
        return None if hostname else "must name a host"
    if scheme == "http":
        try:
            loopback = hostname == "localhost" or ip_address(hostname or "").is_loopback
        except ValueError:
            loopback = False
        if loopback:
            return None
        return "must use https (plain http is allowed only for loopback addresses)"
    if scheme in _FORBIDDEN_SCHEMES:
        return f"must not use the {scheme} scheme"
    return None  # private-use scheme of a native app


# Compare the original text so that path, escaping, query and host remain byte-for-byte identical.
# Native apps may choose a fresh port for each local listener (RFC 8252 §7.3, RFC 9700 §2.1).
_LOCAL_CALLBACK = re.compile(r"http://(localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?([/?].*)?")


def registered_redirect(uri: str, registered: list[str], *, public: bool) -> bool:
    if redirect_uri_problem(uri):
        return False
    if uri in registered:
        return True
    if not public:
        return False
    requested = _LOCAL_CALLBACK.fullmatch(uri)
    if not requested or urlsplit(uri).port is None:
        return False
    return any(
        original.groups() == requested.groups()
        for candidate in registered
        if (original := _LOCAL_CALLBACK.fullmatch(candidate))
    )


def _https_url(value: Any) -> str | None:
    if not isinstance(value, str) or not value or len(value) > MAX_URI_LENGTH:
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    return value if parts.scheme.lower() == "https" and not redirect_uri_problem(value) else None


def _clean_text(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())[:limit]
    return text or None


def _known_scopes(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    known = [s for s in dict.fromkeys(value.split()) if s in SCOPES]
    return " ".join(known) or None


def _invalid(description: str, error: str = "invalid_client_metadata") -> OAuthError:
    return OAuthError(error, description)


def _validated_metadata(body: Any) -> dict[str, Any]:
    """Normalise a registration request; raise `invalid_redirect_uri` / `invalid_client_metadata`."""
    if not isinstance(body, dict):
        raise _invalid("The registration request must be a JSON object.")
    uris = body.get("redirect_uris")
    if not isinstance(uris, list) or not uris:
        raise _invalid("redirect_uris must be a non-empty list.", "invalid_redirect_uri")
    if len(uris) > MAX_REDIRECT_URIS:
        raise _invalid(f"At most {MAX_REDIRECT_URIS} redirect URIs.", "invalid_redirect_uri")
    for uri in uris:
        problem = redirect_uri_problem(uri)
        if problem:
            raise _invalid(f"Redirect URI {problem}.", "invalid_redirect_uri")

    method = body.get("token_endpoint_auth_method") or "none"
    if method not in AUTH_METHODS:
        raise _invalid(f"token_endpoint_auth_method must be one of {', '.join(AUTH_METHODS)}.")

    grant_types = body.get("grant_types") or list(GRANT_TYPES)
    if not isinstance(grant_types, list) or any(g not in GRANT_TYPES for g in grant_types):
        raise _invalid("grant_types may only contain authorization_code and refresh_token.")
    if "authorization_code" not in grant_types:
        raise _invalid("grant_types must include authorization_code.")

    response_types = body.get("response_types") or ["code"]
    if response_types != ["code"]:
        raise _invalid('response_types must be ["code"].')

    extra = {
        key: _clean_text(body.get(key), 200)
        for key in ("software_id", "software_version", "application_type")
        if _clean_text(body.get(key), 200)
    }
    return {
        "redirect_uris": list(dict.fromkeys(uris)),
        "token_endpoint_auth_method": method,
        "grant_types": list(dict.fromkeys(grant_types)),
        "response_types": ["code"],
        "client_name": _clean_text(body.get("client_name"), MAX_NAME_LENGTH) or "",
        "client_uri": _https_url(body.get("client_uri")),
        "logo_uri": _https_url(body.get("logo_uri")),
        "scope": _known_scopes(body.get("scope")),
        "metadata": extra,
    }


def registration_response(row: dict, secret: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "client_id": row["client_id"],
        "client_id_issued_at": int(row["created_at"].timestamp()),
        "redirect_uris": row["redirect_uris"],
        "grant_types": row["grant_types"],
        "response_types": row["response_types"],
        "token_endpoint_auth_method": row["token_endpoint_auth_method"],
        "client_name": row["client_name"] or None,
        "client_uri": row["client_uri"],
        "logo_uri": row["logo_uri"],
        "scope": row["scope"],
    }
    if secret is not None:
        out["client_secret"] = secret
        out["client_secret_expires_at"] = 0
    return {k: v for k, v in out.items() if v is not None}


async def register_client(body: Any) -> dict[str, Any]:
    """RFC 7591 §3. Returns the client information response (with the secret, once)."""
    meta = _validated_metadata(body)
    secret = new_secret(CLIENT_SECRET_PREFIX) if meta["token_endpoint_auth_method"] != "none" else None
    row = await db.fetchrow(
        f"""
        INSERT INTO oauth_clients (client_id, client_secret_hash, client_name, redirect_uris, grant_types,
                                   response_types, token_endpoint_auth_method, scope, client_uri, logo_uri, metadata)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
        RETURNING {_CLIENT_COLUMNS}
        """,
        CLIENT_ID_PREFIX + secrets.token_urlsafe(18),  # an identifier, not a secret
        hash_secret(secret) if secret else None,
        meta["client_name"],
        meta["redirect_uris"],
        meta["grant_types"],
        meta["response_types"],
        meta["token_endpoint_auth_method"],
        meta["scope"],
        meta["client_uri"],
        meta["logo_uri"],
        meta["metadata"],
    )
    assert row is not None
    logger.info("OAuth client registered: %s", row["client_id"])
    return registration_response(row, secret)


# --------------------------------------------------------------------------------------------
# Lookup, including client ID metadata documents (CIMD)
# --------------------------------------------------------------------------------------------


def is_metadata_document_url(client_id: str) -> bool:
    """CIMD client ids are https URLs with a path (draft-ietf-oauth-client-id-metadata-document)."""
    if not client_id.startswith("https://") or len(client_id) > MAX_URI_LENGTH:
        return False
    try:
        parts = urlsplit(client_id)
    except ValueError:
        return False
    return (
        bool(parts.hostname)
        and parts.path not in ("", "/")
        and redirect_uri_problem(client_id) is None
    )


async def fetch_client_metadata(url: str) -> dict[str, Any]:
    """GET a client ID metadata document through the SSRF guard. Tests replace this function."""
    headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
    async with (
        asyncio.timeout(5),
        safe_client(allow_local=False, timeout=5.0, headers=headers) as http,
        http.stream("GET", url) as response,
    ):
        if response.status_code != 200:
            raise ValueError(f"HTTP {response.status_code}")
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            raise ValueError("encoded metadata not accepted")
        body = bytearray()
        async for chunk in response.aiter_bytes():
            if len(body) + len(chunk) > MAX_METADATA_DOCUMENT_BYTES:
                raise ValueError("document too large")
            body.extend(chunk)
        data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    return data


def _as_public_cimd_client(document: dict[str, Any]) -> dict[str, Any]:
    """Read a CIMD document the way SEP-3149 asks: the plural `token_endpoint_auth_methods_supported`
    lists what the client can use, and we pick from the intersection with what we accept (only
    `none` for CIMD clients). The legacy singular field is just a preference. Grant types we do not
    offer (ChatGPT lists jwt-bearer) are ignored rather than fatal; only authorization_code and
    refresh_token are ever issued. An explicit declaration we cannot satisfy is never widened."""
    doc = dict(document)
    supported = doc.get("token_endpoint_auth_methods_supported")
    if supported is not None:
        if not isinstance(supported, list) or "none" not in supported:
            raise _invalid("The client does not support a token endpoint auth method Demarly accepts.")
        doc["token_endpoint_auth_method"] = "none"
    grants = doc.get("grant_types")
    if isinstance(grants, list):
        kept = [g for g in grants if g in GRANT_TYPES]
        if grants and not kept:
            raise _invalid("The client does not use a grant type Demarly offers.")
        doc["grant_types"] = kept
    return doc


async def _load_metadata_document_client(client_id: str) -> dict | None:
    existing = await db.fetchrow(f"SELECT {_CLIENT_COLUMNS} FROM oauth_clients WHERE client_id = $1", client_id)
    if existing is not None:
        fetched = (existing["metadata"] or {}).get("fetched_at")
        if fetched and now().timestamp() - float(fetched) < CIMD_MAX_AGE.total_seconds():
            return existing
    try:
        document = await fetch_client_metadata(client_id)
    except (httpx.HTTPError, UnsafeUrlError, ValueError, TimeoutError, RecursionError) as exc:
        logger.info("Client metadata document could not be used (%s)", type(exc).__name__)
        return None
    if document.get("client_id") != client_id:
        logger.info("Client metadata document names another client_id")
        return None
    try:
        meta = _validated_metadata(_as_public_cimd_client(document))
    except OAuthError:
        logger.info("Client metadata document is invalid")
        return None
    if meta["token_endpoint_auth_method"] != "none":
        logger.info("Client metadata document asks for an unsupported secret")
        return None
    meta["metadata"] = {**meta["metadata"], "cimd": True, "fetched_at": now().timestamp()}
    return await db.fetchrow(
        f"""
        INSERT INTO oauth_clients (client_id, client_name, redirect_uris, grant_types, response_types,
                                   token_endpoint_auth_method, scope, client_uri, logo_uri, metadata)
        VALUES ($1, $2, $3, $4, $5, 'none', $6, $7, $8, $9)
        ON CONFLICT (client_id) DO UPDATE SET
            client_name = EXCLUDED.client_name, redirect_uris = EXCLUDED.redirect_uris,
            grant_types = EXCLUDED.grant_types, scope = EXCLUDED.scope, client_uri = EXCLUDED.client_uri,
            logo_uri = EXCLUDED.logo_uri, metadata = EXCLUDED.metadata, updated_at = now()
        RETURNING {_CLIENT_COLUMNS}
        """,
        client_id,
        meta["client_name"],
        meta["redirect_uris"],
        meta["grant_types"],
        meta["response_types"],
        meta["scope"],
        meta["client_uri"],
        meta["logo_uri"],
        meta["metadata"],
    )


async def get_client(client_id: str | None, *, allow_fetch: bool = False) -> dict | None:
    """A registered client, or (with `allow_fetch`, at the authorization endpoint) a client whose id
    is the URL of its metadata document."""
    if not client_id or len(client_id) > MAX_URI_LENGTH:
        return None
    if client_id.startswith(CLIENT_ID_PREFIX):
        return await db.fetchrow(f"SELECT {_CLIENT_COLUMNS} FROM oauth_clients WHERE client_id = $1", client_id)
    if is_metadata_document_url(client_id):
        if allow_fetch and get_oauth_settings().oauth_cimd_enabled:
            return await _load_metadata_document_client(client_id)
        return await db.fetchrow(f"SELECT {_CLIENT_COLUMNS} FROM oauth_clients WHERE client_id = $1", client_id)
    return None


def client_display(client: dict) -> dict[str, Any]:
    """What the consent page and the Settings list show about a client."""
    host = None
    if client.get("client_uri"):
        host = urlsplit(client["client_uri"]).hostname
    elif is_metadata_document_url(client["client_id"]):
        host = urlsplit(client["client_id"]).hostname
    return {
        "client_id": client["client_id"],
        "name": client["client_name"] or "Unnamed client",
        "uri": client.get("client_uri"),
        "host": host,
        "verified_by_url": bool((client.get("metadata") or {}).get("cimd")),
    }


# --------------------------------------------------------------------------------------------
# Client authentication (token and revocation endpoints)
# --------------------------------------------------------------------------------------------


def _basic_credentials(header: str | None) -> tuple[str, str] | None:
    if not header:
        return None
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "basic":
        return None
    try:
        decoded = base64.b64decode(value.strip(), validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise OAuthError("invalid_client", "Malformed Basic credentials.", status_code=401) from exc
    client_id, sep, secret = decoded.partition(":")
    if not sep:
        raise OAuthError("invalid_client", "Malformed Basic credentials.", status_code=401)
    return unquote(client_id.replace("+", " ")), unquote(secret.replace("+", " "))


async def authenticate_client(form: dict[str, str], authorization: str | None) -> dict:
    """The client making a token or revocation request. Public clients identify themselves with
    `client_id`; confidential clients must also prove their secret (Basic or form body)."""
    basic = _basic_credentials(authorization)
    form_id = form.get("client_id")
    if basic is not None:
        client_id, secret = basic
        if "client_secret" in form:
            raise OAuthError("invalid_request", "Use only one client authentication method.")
        if form_id and form_id != client_id:
            raise OAuthError("invalid_request", "client_id does not match the Basic credentials.")
    else:
        client_id, secret = form_id or "", form.get("client_secret")
    challenge = {"WWW-Authenticate": 'Basic realm="demarly"'} if basic is not None else None
    client = await get_client(client_id)
    if client is None:
        raise OAuthError("invalid_client", "Unknown client.", status_code=401, headers=challenge)
    confidential = client["token_endpoint_auth_method"] != "none"
    if confidential and (not secret or not same(hash_secret(secret), client["client_secret_hash"])):
        raise OAuthError("invalid_client", "Client authentication failed.", status_code=401, headers=challenge)
    await db.execute("UPDATE oauth_clients SET last_used_at = now() WHERE id = $1", client["id"])
    return client
