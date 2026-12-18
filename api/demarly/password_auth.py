"""Single-owner password sessions and login throttling."""

from __future__ import annotations

import asyncio
import hashlib
import re
import secrets
from datetime import datetime
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from fastapi import Request, Response
from starlette.concurrency import run_in_threadpool

from demarly import db
from demarly.client_ip import client_ip
from demarly.errors import ApiError, Forbidden, Unauthorized, Unavailable
from demarly.password_hash import PasswordHash

if TYPE_CHECKING:
    from demarly.auth import Principal
    from demarly.config import Settings

SESSION_COOKIE = "__Host-demarly_session"
SESSION_SECONDS = 12 * 60 * 60
LOGIN_ATTEMPTS = 5
GLOBAL_LOGIN_ATTEMPTS = 30
# An inet network cannot collide with a client address (always /32 or /128).
_GLOBAL_BUCKET = "0.0.0.0/0"
LOGIN_WINDOW_SECONDS = 60
NO_STORE = {"Cache-Control": "no-store"}
_COOKIE_OPTIONS = {"path": "/", "secure": True, "httponly": True, "samesite": "lax"}
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _cookie_hash(request: Request) -> bytes | None:
    token = request.cookies.get(SESSION_COOKIE)
    return hashlib.sha256(token.encode("ascii")).digest() if token and _TOKEN.fullmatch(token) else None


def _browser_origin(value: str) -> str | None:
    parts = urlsplit(value)
    if parts.hostname and (
        parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1", "::1"})
    ):
        return f"{parts.scheme}://{parts.netloc.lower()}"
    return None


class OwnerPasswordAuth:
    def __init__(self, owner: Principal, password: PasswordHash, settings: Settings) -> None:
        self.owner = owner
        self.password = password
        public_origin = _browser_origin(settings.public_api_url)
        self.origins = {origin for origin in settings.web_origin_list if origin == _browser_origin(origin)}
        if public_origin:
            self.origins.add(public_origin)
        self.verifications = asyncio.Semaphore(2)

    def require_origin(self, request: Request) -> None:
        origins = request.headers.getlist("origin")
        if len(origins) != 1 or origins[0] not in self.origins:
            raise Forbidden("This request must come from the Demarly web app.", code="owner_origin_required")

    async def authenticate(self, request: Request) -> Principal:
        token_hash = _cookie_hash(request)
        if token_hash is None or not await db.fetchval(
            """
            SELECT EXISTS (
                SELECT 1 FROM owner_sessions s
                JOIN tenants t ON t.id = s.tenant_id AND t.owner_user_id = s.user_id
                WHERE s.tenant_id = $1 AND s.user_id = $2 AND s.token_hash = $3 AND s.expires_at > now()
            )
            """,
            self.owner.tenant_id,
            self.owner.user_id,
            token_hash,
        ):
            raise Unauthorized("Sign in to continue.", code="owner_sign_in_required", headers=NO_STORE)
        if request.method not in _SAFE_METHODS:
            self.require_origin(request)
        return self.owner

    async def _take_login_attempt(self, bucket: str, limit: int) -> datetime:
        window_end = await db.fetchval(
            """
            INSERT INTO owner_login_limits (tenant_id, client_ip, attempts, window_ends_at)
            VALUES ($1, $2, 1, now() + make_interval(secs => $3))
            ON CONFLICT (tenant_id, client_ip) DO UPDATE
            SET attempts = CASE WHEN owner_login_limits.window_ends_at <= now()
                                THEN 1 ELSE owner_login_limits.attempts + 1 END,
                window_ends_at = CASE WHEN owner_login_limits.window_ends_at <= now()
                                      THEN EXCLUDED.window_ends_at ELSE owner_login_limits.window_ends_at END
            WHERE owner_login_limits.window_ends_at <= now() OR owner_login_limits.attempts < $4
            RETURNING window_ends_at
            """,
            self.owner.tenant_id,
            bucket,
            LOGIN_WINDOW_SECONDS,
            limit,
        )
        if window_end is None:
            raise ApiError(
                "Too many sign-in attempts. Try again in a minute.",
                status_code=429,
                code="owner_login_rate_limited",
                headers={**NO_STORE, "Retry-After": str(LOGIN_WINDOW_SECONDS)},
            )
        return window_end

    async def login(self, request: Request, password: str) -> Response:
        self.require_origin(request)
        # Reserve before scrypt across all workers. Rejected IPs never consume shared capacity.
        async with db.transaction():
            await self._take_login_attempt(client_ip(request), LOGIN_ATTEMPTS)
            window_end = await self._take_login_attempt(_GLOBAL_BUCKET, GLOBAL_LOGIN_ATTEMPTS)
        async with self.verifications:
            valid = await run_in_threadpool(self.password.verify, password)
        if not valid:
            raise Unauthorized("Incorrect password.", code="owner_password_incorrect", headers=NO_STORE)

        token = secrets.token_urlsafe(32)
        async with db.transaction():
            await db.execute(
                """
                DELETE FROM owner_sessions
                WHERE tenant_id = $1 AND user_id = $2 AND (token_hash = $3 OR expires_at <= now())
                """,
                self.owner.tenant_id,
                self.owner.user_id,
                _cookie_hash(request),
            )
            await db.execute(
                """
                INSERT INTO owner_sessions (tenant_id, user_id, token_hash, expires_at)
                VALUES ($1, $2, $3, now() + make_interval(secs => $4))
                """,
                self.owner.tenant_id,
                self.owner.user_id,
                hashlib.sha256(token.encode("ascii")).digest(),
                SESSION_SECONDS,
            )
            await db.execute(
                "DELETE FROM owner_login_limits WHERE tenant_id = $1 AND window_ends_at <= now()",
                self.owner.tenant_id,
            )
            # Only failures count globally. Don't refund into a newer window.
            await db.execute(
                """
                UPDATE owner_login_limits SET attempts = attempts - 1
                WHERE tenant_id = $1 AND client_ip = $2 AND window_ends_at = $3
                """,
                self.owner.tenant_id,
                _GLOBAL_BUCKET,
                window_end,
            )
        response = Response(status_code=204, headers=NO_STORE)
        response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_SECONDS, **_COOKIE_OPTIONS)
        return response

    async def logout(self, request: Request) -> Response:
        self.require_origin(request)
        token_hash = _cookie_hash(request)
        if token_hash is not None:
            await db.execute(
                "DELETE FROM owner_sessions WHERE tenant_id = $1 AND user_id = $2 AND token_hash = $3",
                self.owner.tenant_id,
                self.owner.user_id,
                token_hash,
            )
        response = Response(status_code=204, headers=NO_STORE)
        response.delete_cookie(SESSION_COOKIE, **_COOKIE_OPTIONS)
        return response


def get_password_auth(request: Request) -> OwnerPasswordAuth:
    auth = getattr(request.app.state, "owner_password_auth", None)
    if auth is None:
        raise Unavailable("Owner password authentication is unavailable.")
    return auth
