"""Fixtures for the OAuth package: a real uvicorn server (features `mcp` + `oauth`) whose
PUBLIC_API_URL is its own address, a controllable OAuth clock, and a small hand-written client for
the negative cases (the happy path is driven by the SDK's own `OAuthClientProvider`)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import secrets
import socket
from collections.abc import AsyncIterator, Iterator
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import uvicorn

from demarly.config import get_settings, reset_settings
from demarly.mcp import identity
from demarly.mcp.oauth import clients as oauth_clients
from demarly.mcp.oauth import common
from demarly.mcp.oauth import routes as oauth_routes
from demarly.mcp.oauth import service as oauth_service
from demarly.mcp.oauth.settings import reset_oauth_settings

WEB = "http://localhost:3100"
REDIRECT = "http://127.0.0.1:47011/callback"
ACCEPT = "application/json, text/event-stream"


class _QuietServer(uvicorn.Server):
    def install_signal_handlers(self) -> None:  # pragma: no cover - older uvicorn
        pass

    def capture_signals(self):
        return nullcontext()


@dataclass
class Clock:
    """Moves the OAuth clock (`common.now` and the names bound to it) forward."""

    offset: timedelta = field(default_factory=timedelta)

    def now(self) -> datetime:
        return _real_now() + self.offset

    def advance(self, **kwargs: float) -> None:
        self.offset += timedelta(**kwargs)


_real_now = common.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    c = Clock()
    for module in (common, oauth_service, oauth_clients):
        monkeypatch.setattr(module, "now", c.now)
    return c


@dataclass
class OAuthServer:
    app: Any
    base: str

    def mcp_url(self, link_public_id: str) -> str:
        return f"{self.base}/mcp/l/{link_public_id}"

    def http(self, **kwargs: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.base, timeout=10, trust_env=False, **kwargs)


@pytest.fixture
def _identity_hooks() -> Iterator[None]:
    """Leave `identity`'s hook lists as they were (the app's setup adds the OAuth hooks)."""
    resolvers, hooks = list(identity._RESOLVERS), list(identity._CHALLENGE_HOOKS)
    try:
        yield
    finally:
        identity._RESOLVERS[:] = resolvers
        identity._CHALLENGE_HOOKS[:] = hooks


@pytest.fixture
async def oauth_live(db, principal, monkeypatch, _identity_hooks) -> AsyncIterator[OAuthServer]:
    from demarly.main import create_app

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    monkeypatch.setenv("PUBLIC_API_URL", base)
    monkeypatch.setenv("PUBLIC_WEB_URL", WEB)
    reset_settings()
    reset_oauth_settings()
    oauth_routes.reset_rate_limits()
    app = create_app(get_settings().model_copy(update={"demarly_features": "mcp,oauth"}))
    server = _QuietServer(uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="on", log_level="warning"))
    task = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(15):
            while not server.started:
                if task.done():
                    task.result()
                await asyncio.sleep(0.02)
        yield OAuthServer(app=app, base=base)
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 15)
        monkeypatch.undo()
        reset_settings()
        reset_oauth_settings()
        oauth_routes.reset_rate_limits()


# --------------------------------------------------------------------------------------------
# A hand-written client, faithful to what MCP clients send
# --------------------------------------------------------------------------------------------


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


def query_of(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


@dataclass
class Flow:
    """One client's view of an authorization: registration, PKCE pair, the code and the tokens."""

    server: OAuthServer
    link: dict
    client_id: str = ""
    client_secret: str | None = None
    redirect_uri: str = REDIRECT
    verifier: str = ""
    challenge: str = ""
    state: str = ""
    request_id: str = ""
    code: str = ""
    tokens: dict = field(default_factory=dict)

    @property
    def resource(self) -> str:
        return self.server.mcp_url(self.link["public_id"])

    async def register(self, **metadata: Any) -> dict:
        body = {"client_name": "Test client", "redirect_uris": [self.redirect_uri], **metadata}
        async with self.server.http() as http:
            response = await http.post("/oauth/register", json=body)
        assert response.status_code == 201, response.text
        info = response.json()
        self.client_id = info["client_id"]
        self.client_secret = info.get("client_secret")
        return info

    async def authorize(self, **overrides: Any) -> httpx.Response:
        self.verifier, self.challenge = pkce_pair()
        self.state = secrets.token_urlsafe(16)
        params = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "state": self.state,
            "code_challenge": self.challenge,
            "code_challenge_method": "S256",
            "resource": self.resource,
            "scope": "kb:read kb:write",
        }
        params.update(overrides)
        params = {k: v for k, v in params.items() if v is not None}
        async with self.server.http() as http:
            response = await http.get("/oauth/authorize", params=params)
        assert response.status_code == 302, response.text
        location = response.headers["location"]
        if location.startswith(f"{WEB}/oauth/authorize?request="):
            self.request_id = query_of(location)["request"]
        return response

    async def decide(self, approve: bool = True, **body: Any) -> httpx.Response:
        async with self.server.http() as http:
            return await http.post(f"/api/oauth/requests/{self.request_id}/decision", json={"approve": approve, **body})

    async def approve(self, **body: Any) -> str:
        response = await self.decide(True, **body)
        assert response.status_code == 200, response.text
        query = query_of(response.json()["redirect_url"])
        assert query["state"] == self.state
        self.code = query["code"]
        return self.code

    async def token_request(self, data: dict[str, Any], *, auth: Any = None) -> httpx.Response:
        async with self.server.http() as http:
            return await http.post("/oauth/token", data={k: v for k, v in data.items() if v is not None}, auth=auth)

    async def exchange(self, **overrides: Any) -> httpx.Response:
        data = {
            "grant_type": "authorization_code",
            "code": self.code,
            "redirect_uri": self.redirect_uri,
            "client_id": self.client_id,
            "code_verifier": self.verifier,
            "resource": self.resource,
        }
        data.update(overrides)
        response = await self.token_request(data)
        if response.status_code == 200:
            self.tokens = response.json()
        return response

    async def refresh(self, refresh_token: str | None = None) -> httpx.Response:
        response = await self.token_request(
            {
                "grant_type": "refresh_token",
                "refresh_token": refresh_token or self.tokens["refresh_token"],
                "client_id": self.client_id,
                "resource": self.resource,
            }
        )
        if response.status_code == 200:
            self.tokens = response.json()
        return response

    async def full(self, **register: Any) -> dict:
        """Register, authorize, approve, exchange. Returns the token response."""
        await self.register(**register)
        await self.authorize()
        await self.approve()
        response = await self.exchange()
        assert response.status_code == 200, response.text
        return self.tokens


async def mcp_call(url: str, token: str | None, method: str = "tools/list", params: dict | None = None):
    headers = {"Accept": ACCEPT, "Content-Type": "application/json", "MCP-Protocol-Version": "2025-06-18"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        message["params"] = params
    async with httpx.AsyncClient(timeout=10, trust_env=False) as http:
        return await http.post(url, json=message, headers=headers)


@pytest.fixture
def flow(oauth_live: OAuthServer, make_link):
    async def factory(link: dict | None = None, **link_kwargs: Any) -> Flow:
        link = link or await make_link(
            kind="claude", label="Claude account", scopes=["kb:read", "kb:write", "handoffs:work"], **link_kwargs
        )
        return Flow(server=oauth_live, link=link)

    return factory
