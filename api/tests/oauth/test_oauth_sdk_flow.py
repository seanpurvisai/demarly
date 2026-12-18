"""The whole flow driven by the `mcp` SDK's own OAuth client (`OAuthClientProvider`, SDK 2.3.0)
against a real server: 401 challenge -> protected resource metadata -> authorization server
metadata -> dynamic registration -> authorize -> consent decision -> token -> MCP calls ->
refresh rotation -> revocation."""

from __future__ import annotations

import time
from typing import Any

import httpx
import httpx2
from mcp import Client
from mcp.client.auth import OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import AuthorizationCodeResult, OAuthClientInformationFull, OAuthClientMetadata, OAuthToken

from demarly import db
from tests.oauth.conftest import REDIRECT, WEB, mcp_call, query_of


class MemoryStorage:
    def __init__(self) -> None:
        self.tokens: OAuthToken | None = None
        self.client_info: OAuthClientInformationFull | None = None

    async def get_tokens(self) -> OAuthToken | None:
        return self.tokens

    async def set_tokens(self, tokens: OAuthToken) -> None:
        self.tokens = tokens

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        return self.client_info

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self.client_info = client_info


class Browser:
    """Plays the user: follows the authorization URL to the consent page and answers it."""

    def __init__(self, base: str, *, approve: bool = True) -> None:
        self.base = base
        self.approve = approve
        self.seen_view: dict[str, Any] | None = None
        self.redirect_url: str | None = None

    async def redirect_handler(self, authorization_url: str) -> None:
        async with httpx.AsyncClient(timeout=10, trust_env=False) as http:
            response = await http.get(authorization_url)
            assert response.status_code == 302, response.text
            consent = response.headers["location"]
            assert consent.startswith(f"{WEB}/oauth/authorize?request=")
            request_id = query_of(consent)["request"]
            view = await http.get(f"{self.base}/api/oauth/requests/{request_id}")
            assert view.status_code == 200, view.text
            self.seen_view = view.json()
            decision = await http.post(
                f"{self.base}/api/oauth/requests/{request_id}/decision", json={"approve": self.approve}
            )
            assert decision.status_code == 200, decision.text
            self.redirect_url = decision.json()["redirect_url"]

    async def callback_handler(self) -> AuthorizationCodeResult:
        assert self.redirect_url is not None
        query = query_of(self.redirect_url)
        return AuthorizationCodeResult(code=query.get("code", ""), state=query.get("state"), iss=query.get("iss"))


def provider_for(url: str, storage: MemoryStorage, browser: Browser) -> OAuthClientProvider:
    return OAuthClientProvider(
        server_url=url,
        client_metadata=OAuthClientMetadata(
            client_name="SDK test client",
            redirect_uris=[REDIRECT],
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
        ),
        storage=storage,
        redirect_handler=browser.redirect_handler,
        callback_handler=browser.callback_handler,
    )


async def test_sdk_client_full_flow(oauth_live, make_link):
    link = await make_link(kind="claude", label="Claude account", scopes=["kb:read", "handoffs:work"])
    url = oauth_live.mcp_url(link["public_id"])
    storage, browser = MemoryStorage(), Browser(oauth_live.base)
    provider = provider_for(url, storage, browser)

    async with (
        httpx2.AsyncClient(auth=provider, timeout=httpx2.Timeout(10, read=30)) as http,
        Client(streamable_http_client(url, http_client=http)) as client,
    ):
        tools = {tool.name for tool in (await client.list_tools()).tools}
        assert "demarly_whoami" in tools
        whoami = (await client.call_tool("demarly_whoami", {})).structured_content
        assert whoami["link"]["id"] == link["public_id"]
        assert set(whoami["scopes"]) == {"kb:read", "handoffs:work"}

        # The consent page saw the right link and scopes, and the client registered dynamically.
        assert browser.seen_view is not None
        assert browser.seen_view["link"]["label"] == "Claude account"
        assert browser.seen_view["client"]["name"] == "SDK test client"
        assert set(browser.seen_view["scopes"]) == {"kb:read", "handoffs:work"}
        assert storage.client_info is not None and storage.client_info.client_id.startswith("dmc_")
        first = storage.tokens
        assert first is not None and first.refresh_token and first.access_token.startswith("dmoa_")

        # Refresh rotation: pretend the access token expired; the provider refreshes before the call.
        provider.context.token_expiry_time = time.time() - 1
        assert (await client.call_tool("demarly_whoami", {})).structured_content["link"]["id"] == link["public_id"]
        second = storage.tokens
        assert second is not None
        assert second.access_token != first.access_token and second.refresh_token != first.refresh_token

    # The rotated-away access token no longer works; the new one does.
    assert (await mcp_call(url, first.access_token)).status_code == 401
    assert (await mcp_call(url, second.access_token)).status_code == 200

    # The link is active and was seen; one grant exists and is listed for the Settings UI.
    row = await db.fetchrow("SELECT status, last_seen_at FROM agent_links WHERE id = $1", link["id"])
    assert row["status"] == "active" and row["last_seen_at"] is not None
    async with oauth_live.http() as api:
        grants = (await api.get(f"/api/oauth/links/{link['id']}/grants")).json()
        assert [g["client"]["name"] for g in grants] == ["SDK test client"]
        assert grants[0]["last_used_at"] is not None

        # Revocation (RFC 7009) by the client ends the grant.
        response = await api.post(
            "/oauth/revoke", data={"token": second.refresh_token, "client_id": storage.client_info.client_id}
        )
        assert response.status_code == 200
    assert (await mcp_call(url, second.access_token)).status_code == 401
    actions = [r["action"] for r in await db.fetch("SELECT action FROM activity_log ORDER BY seq")]
    assert "oauth.grant_created" in actions and "oauth.grant_revoked" in actions


async def test_sdk_client_denied_consent(oauth_live, make_link):
    link = await make_link(kind="chatgpt", label="ChatGPT")
    url = oauth_live.mcp_url(link["public_id"])
    browser = Browser(oauth_live.base, approve=False)
    provider = provider_for(url, MemoryStorage(), browser)
    async with httpx2.AsyncClient(auth=provider, timeout=httpx2.Timeout(10, read=30)) as http:
        try:
            async with Client(streamable_http_client(url, http_client=http)) as client:
                await client.list_tools()
        except BaseException as exc:  # the SDK raises (inside a task group) when no code comes back
            assert "code" in repr(exc).lower() or "auth" in repr(exc).lower()
        else:
            raise AssertionError("a denied consent must not yield a session")
    assert query_of(browser.redirect_url or "")["error"] == "access_denied"
    assert await db.fetchval("SELECT count(*) FROM oauth_grants") == 0
