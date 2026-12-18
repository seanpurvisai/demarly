"""HTTP plumbing for the public OAuth endpoints: a per-IP rate limiter, strict form parsing and a
CORS layer that lets browser-based MCP clients call discovery, registration, token and revocation
from any origin (without cookies)."""

from __future__ import annotations

import time
from collections import deque
from urllib.parse import parse_qs

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from demarly.mcp.oauth.common import OAuthError

MAX_FORM_BYTES = 16 * 1024


class WindowLimiter:
    """At most `limit` events per `window` seconds per key, in this process."""

    def __init__(self, limit: int, window: float = 3600.0, max_keys: int = 10_000) -> None:
        self.limit = limit
        self.window = window
        self.max_keys = max_keys
        self._events: dict[str, deque[float]] = {}

    def allow(self, key: str) -> bool:
        stamp = time.monotonic()
        events = self._events.get(key)
        if events is None:
            if len(self._events) >= self.max_keys:
                self._prune(stamp)
            events = self._events.setdefault(key, deque())
        while events and stamp - events[0] > self.window:
            events.popleft()
        if len(events) >= self.limit:
            return False
        events.append(stamp)
        return True

    def _prune(self, stamp: float) -> None:
        for key in [k for k, v in self._events.items() if not v or stamp - v[-1] > self.window]:
            del self._events[key]
        if len(self._events) >= self.max_keys:
            self._events.clear()


def parse_form(body: bytes, content_type: str | None) -> dict[str, str]:
    """`application/x-www-form-urlencoded` only; every parameter at most once (RFC 6749 §3.2)."""
    if (content_type or "").split(";")[0].strip().lower() != "application/x-www-form-urlencoded":
        raise OAuthError("invalid_request", "Send the request as application/x-www-form-urlencoded.")
    if len(body) > MAX_FORM_BYTES:
        raise OAuthError("invalid_request", "The request is too large.")
    try:
        parsed = parse_qs(body.decode("utf-8"), keep_blank_values=False, strict_parsing=False, max_num_fields=50)
    except (UnicodeDecodeError, ValueError) as exc:
        raise OAuthError("invalid_request", "The request body could not be parsed.") from exc
    repeated = sorted(k for k, v in parsed.items() if len(v) > 1)
    if repeated:
        raise OAuthError("invalid_request", f"Parameters must not repeat: {', '.join(repeated)}.")
    return {k: v[0] for k, v in parsed.items()}


PUBLIC_PATHS = ("/oauth/token", "/oauth/register", "/oauth/revoke")
PUBLIC_PREFIXES = ("/.well-known/oauth-",)
_ALLOW_HEADERS = "Authorization, Content-Type, MCP-Protocol-Version, Accept"


def is_public_path(path: str) -> bool:
    return (
        path in PUBLIC_PATHS
        or path.startswith(PUBLIC_PREFIXES)
        or path.endswith("/.well-known/oauth-protected-resource")
    )


class PublicCorsMiddleware:
    """`Access-Control-Allow-Origin: *` (no credentials) on the public OAuth endpoints, answering
    their preflights itself. Everything else is left to the app's own CORS configuration."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not is_public_path(scope.get("path", "")):
            await self.app(scope, receive, send)
            return
        headers = {k.lower(): v for k, v in scope.get("headers") or []}
        has_origin = b"origin" in headers
        if scope.get("method") == "OPTIONS" and has_origin and b"access-control-request-method" in headers:
            await send(
                {
                    "type": "http.response.start",
                    "status": 204,
                    "headers": [
                        (b"access-control-allow-origin", b"*"),
                        (b"access-control-allow-methods", b"GET, POST, OPTIONS"),
                        (b"access-control-allow-headers", _ALLOW_HEADERS.encode()),
                        (b"access-control-max-age", b"600"),
                        (b"vary", b"Origin"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": b""})
            return

        async def send_with_cors(message: Message) -> None:
            if message["type"] == "http.response.start" and has_origin:
                out = MutableHeaders(scope=message)
                # The app's CORS layer may have answered for a local origin with credentials; the
                # public endpoints never use cookies, so the wildcard is the honest answer.
                if "access-control-allow-credentials" in out:
                    del out["access-control-allow-credentials"]
                out["Access-Control-Allow-Origin"] = "*"
                out["Access-Control-Expose-Headers"] = "WWW-Authenticate, X-Request-Id"
            await send(message)

        await self.app(scope, receive, send_with_cors)
