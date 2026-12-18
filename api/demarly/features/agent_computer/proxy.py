"""The screen proxy: serves a live screen to the browser under a sealed capability path.

``/api/computer-screen/<capability>/<path>`` (HTTP GET and WebSocket). The capability, not a
session, names the agent; `service.authorize_screen` re-checks it against the database. For the
local fake the proxy serves the screen itself. For an upstream noVNC origin (Boat) it exchanges
the provider token for an HTTP port cookie and uses the token for the WebSocket upgrade. Both
stay server-side. Open WebSockets are re-authorized every few seconds and closed when the
view is revoked (reconnect, VM stop) or the control lease ends (hand back, expiry).

Logs carry a random connection id and the policy, never the capability, the provider URL or
request headers (after Rakazo's screen.proxy diagnostics).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import WebSocket
from fastapi.responses import Response, StreamingResponse
from starlette.websockets import WebSocketDisconnect, WebSocketState

from demarly.config import get_settings
from demarly.features.managed_agents.provider import ProviderError

from .capability import open_capability
from .provider import SCREEN_HEIGHT, SCREEN_WIDTH, FakeComputerProvider, LiveTarget, render_fake_screen
from .screen_page import render_page, render_vnc_page
from .service import ScreenSession, authorize_screen

logger = logging.getLogger(__name__)

REVALIDATE_SECONDS = 2.0
FRAME_INTERVAL_SECONDS = 0.5
KEEPALIVE_FRAME_SECONDS = 5.0
CLOSE_REVOKED = 4403
_PATH_RE = re.compile(r"^(?:[A-Za-z0-9._~\-]+/)*[A-Za-z0-9._~\-]*$")
# Bodies are re-streamed decoded, so content-length and content-encoding are not passed on.
_PASS_HEADERS = ("content-type", "etag", "last-modified")
LOCAL_FRAME_ANCESTORS = "http://localhost:* http://127.0.0.1:*"
# Every screen document runs as an opaque origin, even if opened outside the app's sandboxed
# frame: a screen page (or a file the VM serves) can never act on the API origin's cookies.
SANDBOX = "sandbox allow-scripts"
# What the browser may fetch from an upstream noVNC origin: the RFB module tree and the socket.
_UPSTREAM_PREFIXES = ("core/", "vendor/")
UPSTREAM_SOCKET = "websockify"
_PORT_COOKIE = "_port_auth"
_COOKIE_VALUE = re.compile(r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]+")

Authorize = Callable[..., Awaitable[ScreenSession | None]]


def _frame_ancestors() -> str:
    settings = get_settings()
    origins = settings.web_origin_list
    if settings.auth_mode == "local":
        origins = [*origins, LOCAL_FRAME_ANCESTORS]
    return " ".join(origins) or "'none'"


def _base_headers() -> dict[str, str]:
    return {
        "Cache-Control": "no-store, no-transform",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Cross-Origin-Resource-Policy": "cross-origin",
    }


def forbidden() -> Response:
    return Response(status_code=403, headers=_base_headers())


def safe_path(path: str) -> str | None:
    """A relative upstream path with no dot segments, schemes or encoded tricks."""
    if len(path) > 512 or not _PATH_RE.fullmatch(path):
        return None
    if any(part in (".", "..") for part in path.split("/")):
        return None
    return path


_HOST_RE = re.compile(r"^[A-Za-z0-9.\-]+(?::[0-9]{1,5})?$")


def screen_page(host: str, *, fake: bool, interactive: bool) -> Response:
    """The page the app frames. Ours in both cases; for an upstream screen it imports noVNC's
    modules from the same capability path (allowed by host source, since modules carry no nonce)."""
    nonce = secrets.token_urlsafe(16)
    host = host if _HOST_RE.fullmatch(host) else "localhost"
    if fake:
        body = render_page(nonce=nonce, width=SCREEN_WIDTH, height=SCREEN_HEIGHT)
        scripts = f"'nonce-{nonce}'"
    else:
        body = render_vnc_page(nonce=nonce, interactive=interactive)
        scripts = f"'nonce-{nonce}' http://{host} https://{host}"
    csp = (
        f"default-src 'none'; script-src {scripts}; style-src 'nonce-{nonce}' 'unsafe-inline'; "
        f"img-src data: blob:; connect-src ws://{host} wss://{host}; base-uri 'none'; form-action 'none'; "
        f"frame-ancestors {_frame_ancestors()}; {SANDBOX}"
    )
    return Response(
        body, media_type="text/html; charset=utf-8", headers={**_base_headers(), "Content-Security-Policy": csp}
    )


def fake_page(host: str) -> Response:
    return screen_page(host, fake=True, interactive=False)


async def _fetch_module(client: httpx.AsyncClient, target: LiveTarget, url: httpx.URL) -> httpx.Response:
    async def get(url: httpx.URL, *, cookie: str | None = None) -> httpx.Response:
        # Use only the selected port's cookie, independently of the HTTP client's cookie jar.
        headers = {"Cookie": f"{_PORT_COOKIE}={cookie}"} if cookie is not None else None
        return await client.send(httpx.Request("GET", url, headers=headers), stream=True, follow_redirects=False)

    if "_token" not in target.query:
        return await get(url.copy_merge_params(target.query))

    auth = target.port_auth
    for attempt in range(2):
        async with auth.lock:
            if auth.cookie is None or auth.cookie.is_expired():
                bootstrap = await get(url.copy_merge_params(target.query))
                cookie = next(
                    (
                        c for c in bootstrap.cookies.jar
                        if c.name == _PORT_COOKIE and c.value and _COOKIE_VALUE.fullmatch(c.value)
                        and not c.is_expired()
                    ),
                    None,
                )
                if bootstrap.status_code != 302 or cookie is None:
                    return bootstrap
                auth.cookie = cookie
                await bootstrap.aclose()
            cookie = auth.cookie

        upstream = await get(url, cookie=cookie.value)
        if upstream.status_code not in (401, 403, 302):
            return upstream
        # A cached port cookie can be revoked independently of the URL. Re-exchange once.
        async with auth.lock:
            if auth.cookie is cookie:
                auth.cookie = None
        if attempt == 0:
            await upstream.aclose()
    return upstream


async def serve_http(
    token: str, path: str, *, host: str, query: list[tuple[str, str]], http: httpx.AsyncClient | None = None
) -> Response:
    session = await authorize_screen(open_capability(token), opening=True)
    clean = safe_path(path)
    if session is None or clean is None:
        return forbidden()
    if isinstance(session.provider, FakeComputerProvider):
        return fake_page(host) if clean in ("", "index.html") else forbidden()
    if clean in ("", "index.html"):
        return screen_page(host, fake=False, interactive=session.interactive)
    if not clean.startswith(_UPSTREAM_PREFIXES):
        return forbidden()
    try:
        target = await session.provider.live_target(session.sandbox_id, session.cap.policy)  # type: ignore[arg-type]
    except ProviderError:
        logger.warning("screen.proxy.target_unavailable policy=%s", session.cap.policy)
        return Response(status_code=502, headers=_base_headers())
    if target.kind != "upstream":
        return forbidden()
    params = [(k, v) for k, v in query if k != "_token"]
    url = httpx.URL(f"{target.base_url}/{clean}", params=params)
    owns = http is None
    client = http or httpx.AsyncClient(timeout=20.0, follow_redirects=False)
    try:
        upstream = await _fetch_module(client, target, url)
    except httpx.HTTPError:
        if owns:
            await client.aclose()
        logger.warning("screen.proxy.http_failed policy=%s", session.cap.policy)
        return Response(status_code=502, headers=_base_headers())
    if not upstream.is_success and upstream.status_code != 304:
        await upstream.aclose()
        if owns:
            await client.aclose()
        logger.warning(
            "screen.proxy.http_upstream_response policy=%s status=%s", session.cap.policy, upstream.status_code
        )
        return Response(status_code=502, headers=_base_headers())
    headers = {k: v for k, v in upstream.headers.items() if k.lower() in _PASS_HEADERS}
    headers.update(_base_headers())
    headers["Content-Security-Policy"] = f"frame-ancestors {_frame_ancestors()}; {SANDBOX}"
    # The framed page has an opaque origin, so its module requests are CORS requests from "null".
    # They carry no credentials; the capability in the path is the only authority.
    headers["Access-Control-Allow-Origin"] = "*"

    async def body():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await upstream.aclose()
            if owns:
                await client.aclose()

    return StreamingResponse(body(), status_code=upstream.status_code, headers=headers)


async def _close(ws: WebSocket, code: int) -> None:
    if ws.application_state != WebSocketState.DISCONNECTED:
        with contextlib.suppress(Exception):
            await ws.close(code)


async def _watch(session: ScreenSession, authorize: Authorize, interval: float) -> None:
    """Return when the capability no longer authorizes this screen."""
    while True:
        await asyncio.sleep(interval)
        if await authorize(session.cap, opening=False) is None:
            return


async def serve_fake_socket(
    ws: Any,
    session: ScreenSession,
    *,
    authorize: Authorize = authorize_screen,
    revalidate: float = REVALIDATE_SECONDS,
    frame_interval: float = FRAME_INTERVAL_SECONDS,
) -> str:
    """Run the fake screen protocol on an accepted socket. Returns why it ended."""
    provider: FakeComputerProvider = session.provider  # type: ignore[assignment]
    sandbox = session.sandbox_id
    interactive = session.interactive

    async def frames() -> None:
        revision, sent_at = None, 0.0
        while True:
            state = await provider.state(sandbox)
            now = time.monotonic()
            if state["revision"] != revision or now - sent_at >= KEEPALIVE_FRAME_SECONDS:
                svg = render_fake_screen(state, clock=time.time())
                await ws.send_text(json.dumps({"type": "frame", "svg": svg, "interactive": interactive}))
                revision, sent_at = state["revision"], now
            await asyncio.sleep(frame_interval)

    async def inputs() -> None:
        while True:
            raw = await ws.receive_text()
            if not interactive or len(raw) > 512:
                continue  # view-only sessions drop input, as a view-only VNC server does
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            # Input is re-authorized per event: a lease that just ended must not type one more key.
            if await authorize(session.cap, opening=False) is None:
                return
            with contextlib.suppress(ProviderError):
                await provider.apply_input(sandbox, event)

    return await _race(frames(), inputs(), _watch(session, authorize, revalidate), fake_socket=ws)


async def _race(
    frames: Awaitable[None], inputs: Awaitable[None], watch: Awaitable[None], *, fake_socket: Any = None
) -> str:
    tasks = {
        asyncio.ensure_future(frames): "upstream",
        asyncio.ensure_future(inputs): "client",
        asyncio.ensure_future(watch): "revoked",
    }
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()
    for task in pending:
        with contextlib.suppress(BaseException):
            await task
    finished = next(iter(done))
    reason = tasks[finished]
    exc = None if finished.cancelled() else finished.exception()
    if isinstance(exc, WebSocketDisconnect):
        reason = "client"
    if reason == "revoked" or (reason == "client" and exc is None):
        if fake_socket is not None:
            with contextlib.suppress(Exception):
                await fake_socket.send_text(json.dumps({"type": "revoked"}))
        reason = "revoked"
    return reason


def upstream_socket_url(base_url: str, path: str, query: dict[str, str]) -> str:
    parts = urlsplit(base_url)
    scheme = "wss" if parts.scheme == "https" else "ws"
    url = f"{scheme}://{parts.netloc}{parts.path.rstrip('/')}/{path}"
    return url + (f"?{urlencode(query)}" if query else "")


async def pipe_upstream(
    ws: Any,
    upstream: Any,
    session: ScreenSession,
    *,
    authorize: Authorize = authorize_screen,
    revalidate: float = REVALIDATE_SECONDS,
) -> str:
    """Copy frames both ways between an accepted browser socket and an open upstream socket."""

    async def down() -> None:
        async for message in upstream:
            if isinstance(message, bytes):
                await ws.send_bytes(message)
            else:
                await ws.send_text(message)

    async def up() -> None:
        while True:
            message = await ws.receive()
            if message.get("type") == "websocket.disconnect":
                raise WebSocketDisconnect(message.get("code", 1000))
            data = message.get("bytes")
            if data is None:
                data = message.get("text")
            if data is not None:
                await upstream.send(data)

    return await _race(down(), up(), _watch(session, authorize, revalidate))


async def serve_socket(ws: WebSocket, token: str, path: str) -> None:
    connection = secrets.token_hex(6)
    session = await authorize_screen(open_capability(token), opening=True)
    clean = safe_path(path)
    if session is None or clean is None:
        await ws.close(CLOSE_REVOKED)
        return
    policy = session.cap.policy
    if isinstance(session.provider, FakeComputerProvider):
        if clean != "ws":
            await ws.close(CLOSE_REVOKED)
            return
        await ws.accept()
        reason = await serve_fake_socket(ws, session)
        logger.info("screen.proxy.websocket_closed id=%s policy=%s by=%s", connection, policy, reason)
        await _close(ws, CLOSE_REVOKED if reason == "revoked" else 1000)
        return
    if clean != UPSTREAM_SOCKET:
        await ws.close(CLOSE_REVOKED)
        return
    try:
        target = await session.provider.live_target(session.sandbox_id, policy)  # type: ignore[arg-type]
    except ProviderError:
        await ws.close(1011)
        return
    if target.kind != "upstream":
        await ws.close(CLOSE_REVOKED)
        return
    from websockets.asyncio.client import connect

    origin = urlsplit(target.base_url)
    requested = list(ws.scope.get("subprotocols") or [])
    try:
        async with connect(
            upstream_socket_url(target.base_url, clean, target.query),
            origin=f"{origin.scheme}://{origin.netloc}",
            subprotocols=requested or None,
            open_timeout=10,
            max_size=2**24,
        ) as upstream:
            await ws.accept(subprotocol=upstream.subprotocol)
            logger.info("screen.proxy.websocket_upgraded id=%s policy=%s", connection, policy)
            reason = await pipe_upstream(ws, upstream, session)
    except Exception as exc:  # any upstream failure closes the screen
        logger.warning("screen.proxy.websocket_error id=%s policy=%s kind=%s", connection, policy, type(exc).__name__)
        await _close(ws, 1011)
        return
    logger.info("screen.proxy.websocket_closed id=%s policy=%s by=%s", connection, policy, reason)
    await _close(ws, CLOSE_REVOKED if reason == "revoked" else 1000)
