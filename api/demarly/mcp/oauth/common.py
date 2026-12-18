"""Shared pieces of the OAuth package: the error type, secrets and hashing, PKCE, URLs, the clock.

Everything secret (codes, access and refresh tokens, client secrets) is 256 random bits behind a
recognisable prefix, and only its SHA-256 is stored. Comparisons of presented values against stored
ones go through `hmac.compare_digest`.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode, urlsplit, urlunsplit

from demarly.mcp.oauth.settings import issuer

CODE_PREFIX = "dmoc_"
ACCESS_PREFIX = "dmoa_"
REFRESH_PREFIX = "dmor_"
CLIENT_ID_PREFIX = "dmc_"
CLIENT_SECRET_PREFIX = "dmcs_"
REQUEST_PREFIX = "oar_"

MCP_PATH = "/mcp/l/"
_LINK_ID = re.compile(r"^lnk_[a-z0-9]{4,64}$")
_CHALLENGE = re.compile(r"^[A-Za-z0-9_-]{43}$")
_VERIFIER = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
MAX_TOKEN_LENGTH = 200


class OAuthError(Exception):
    """An RFC 6749 error: `{"error": code, "error_description": ...}`."""

    def __init__(self, error: str, description: str, *, status_code: int = 400, headers: dict | None = None):
        super().__init__(description)
        self.error = error
        self.description = description
        self.status_code = status_code
        self.headers = headers or {}

    def body(self) -> dict[str, str]:
        return {"error": self.error, "error_description": self.description}


def now() -> datetime:
    """The OAuth clock. Every expiry is computed and checked against this, so tests can move it."""
    return datetime.now(UTC)


def new_secret(prefix: str) -> str:
    return prefix + secrets.token_urlsafe(32)


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def same(a: str | None, b: str | None) -> bool:
    if a is None or b is None:
        return False
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def looks_like(value: Any, prefix: str) -> bool:
    return isinstance(value, str) and value.startswith(prefix) and len(value) <= MAX_TOKEN_LENGTH


def valid_challenge(value: str | None) -> bool:
    return bool(value) and _CHALLENGE.fullmatch(value or "") is not None


def pkce_matches(verifier: str | None, challenge: str) -> bool:
    """RFC 7636 S256: BASE64URL(SHA256(verifier)) == challenge."""
    if not verifier or _VERIFIER.fullmatch(verifier) is None:
        return False
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    computed = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return same(computed, challenge)


# --------------------------------------------------------------------------------------------
# URLs (all built from PUBLIC_API_URL, never from the request's Host header)
# --------------------------------------------------------------------------------------------


def _issuer_parts() -> tuple[str, str, str]:
    parts = urlsplit(issuer())
    return parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/")


def origin() -> str:
    scheme, netloc, _ = _issuer_parts()
    return f"{scheme}://{netloc}"


def base_path() -> str:
    """The path part of the issuer ("" for a root issuer)."""
    return _issuer_parts()[2]


def endpoint(path: str) -> str:
    return issuer() + path


def valid_link_id(value: str) -> bool:
    return _LINK_ID.fullmatch(value or "") is not None


def resource_url(link_public_id: str) -> str:
    """The MCP URL of a link, which is also its RFC 8707 resource identifier (token audience)."""
    return f"{issuer()}{MCP_PATH}{link_public_id}"


def resource_metadata_url(link_public_id: str) -> str:
    """RFC 9728 §3.1: the well-known segment goes between the host and the resource's path."""
    return f"{origin()}/.well-known/oauth-protected-resource{base_path()}{MCP_PATH}{link_public_id}"


def link_id_from_resource(resource: str | None) -> str | None:
    """The link public id named by a resource indicator, or None when it is not one of our MCP URLs.

    Scheme and host compare case-insensitively; one trailing slash is tolerated; a query or fragment
    is refused (RFC 8707 §2)."""
    if not resource or len(resource) > 2048:
        return None
    try:
        parts = urlsplit(resource)
    except ValueError:
        return None
    if parts.query or parts.fragment or "@" in parts.netloc:
        return None
    scheme, netloc, base = _issuer_parts()
    if parts.scheme.lower() != scheme or parts.netloc.lower() != netloc:
        return None
    path = parts.path[:-1] if parts.path.endswith("/") else parts.path
    prefix = base + MCP_PATH
    if not path.startswith(prefix):
        return None
    candidate = path[len(prefix) :]
    return candidate if valid_link_id(candidate) else None


def link_id_from_metadata_path(path: str) -> str | None:
    """`/.well-known/oauth-protected-resource/<rest>`: <rest> must be `<issuer path>/mcp/l/<link>`."""
    path = "/" + path.strip("/")
    prefix = base_path() + MCP_PATH
    if not path.startswith(prefix):
        return None
    candidate = path[len(prefix) :]
    return candidate if valid_link_id(candidate) else None


def with_query(url: str, params: dict[str, str | None]) -> str:
    """Append parameters to a URL that may already carry a query (RFC 6749 §3.1.2)."""
    parts = urlsplit(url)
    extra = urlencode({k: v for k, v in params.items() if v is not None})
    query = f"{parts.query}&{extra}" if parts.query else extra
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))
