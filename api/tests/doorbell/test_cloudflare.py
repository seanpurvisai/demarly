"""Hosted browser contract tests without Cloudflare credentials or vendor accounts."""

import asyncio
import json
from uuid import UUID

import httpx
import pytest

from demarly import auth, jobs, secrets
from demarly.errors import NotFound
from demarly.features.doorbell import config, hosted_setup, service
from demarly.features.doorbell.browser import GROK_BOT, BrowserResult, BrowserSession
from demarly.features.doorbell.cloudflare import BrowserRunError, ChatNotReady, CloudflareBrowser, LiveSetup
from demarly.features.doorbell.local import open_page
from tests.doorbell import test_doorbell as local_tests
from tests.handoffs.support import make_agent

LIVE_URL = "https://live.browser.run/ui/view?wss=opaque-test-capability"
chat = local_tests.chat


@pytest.fixture
def cloudflare_env(monkeypatch):
    monkeypatch.setenv("DOORBELL_BACKEND", "cloudflare")
    monkeypatch.setenv("DOORBELL_CF_ACCOUNT_ID", "0" * 32)
    monkeypatch.setenv("DOORBELL_CF_API_TOKEN", "dummy-test-value")
    monkeypatch.setenv("DOORBELL_CF_DOMAINS", '{"grok_bot":["api.cursor.com"]}')
    monkeypatch.setenv("DOORBELL_MUSE_TARGET", json.dumps({
        "chat_path": "/chat",
        "composer": "#composer",
        "send": "#send",
        "signed_in": "#signed-in",
        "signed_out": "#signed-out",
    }))


def test_target_configuration_is_opt_in_and_exact(cloudflare_env, monkeypatch):
    assert isinstance(service.configured_browser(), CloudflareBrowser)
    muse = config.target_by_name("muse")
    assert muse.is_chat("https://muse.ai/chat")
    for wrong in (
        "https://muse.ai/chat?other=1", "https://muse.ai/chat#other", "https://muse.ai/settings",
        "https://muse.ai.evil.test/chat", "https://muse.ai@evil.test/chat", "http://muse.ai/chat",
    ):
        assert not muse.is_chat(wrong)
    assert config.allowed_domains("grok_bot", "cursor.com") == ["cursor.com", "api.cursor.com"]
    monkeypatch.setenv("DOORBELL_CF_DOMAINS", '{"muse":["*muse.ai","https://evil.test"]}')
    with pytest.raises(ValueError):
        config.allowed_domains("muse", "muse.ai")
    monkeypatch.delenv("DOORBELL_BACKEND")
    with pytest.raises(KeyError):
        config.target_by_name("muse")


@pytest.mark.parametrize("invalid_view", [False, True])
async def test_live_view_uses_tab_only_and_cleans_up_after_failure(cloudflare_env, monkeypatch, invalid_view):
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.cloudflare.com"
        assert request.headers["authorization"] == "Bearer dummy-test-value"
        route = request.url.path.split("/devtools/browser", maxsplit=1)[1]
        calls.append((request.method, route, dict(request.url.params), json.loads(request.content or "{}")))
        if route == "":
            return httpx.Response(200, json={"sessionId": "browser-1", "webSocketDebuggerUrl": "ignored"})
        if route.endswith("/json/new"):
            return httpx.Response(200, json={"id": "tab-1"})
        if route.endswith("/live_view"):
            url = "https://live.browser.run@other.test/ui/view" if invalid_view else LIVE_URL
            return httpx.Response(200, json={"devtoolsFrontendUrl": url})
        return httpx.Response(204)

    client = httpx.AsyncClient

    def mock_client(**kwargs):
        return client(transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", mock_client)
    provider = CloudflareBrowser()
    if invalid_view:
        with pytest.raises(BrowserRunError, match="invalid Live View URL"):
            await provider.start_sign_in(GROK_BOT)
    else:
        live = await provider.start_sign_in(GROK_BOT)
        assert live == LiveSetup("browser-1", "tab-1", LIVE_URL)
        assert LIVE_URL not in repr(live)
        await provider.close(live.browser_id)
    assert calls == [
        ("POST", "", {"keep_alive": "300000", "recording": "false"},
         {"guardrails": {"allowedDomains": ["cursor.com", "api.cursor.com"]}}),
        ("PUT", "/browser-1/json/new", {"url": GROK_BOT.entry_url}, {}),
        ("POST", "/browser-1/live_view", {}, {"mode": "tab", "targetId": "tab-1", "expiresInMs": 300000}),
        ("DELETE", "/browser-1", {}, {}),
    ]
    assert provider.message("ho_23456789abcd") == "Check your Demarly inbox."


async def test_hosted_send_uses_only_the_fixed_nudge_in_chromium(cloudflare_env, monkeypatch, chat):
    server, target = chat

    def fake_transport(self, target, session):
        return open_page(session=session)

    monkeypatch.setattr(CloudflareBrowser, "open_ring_page", fake_transport)
    provider = CloudflareBrowser()
    session = await local_tests._sign_in(target)
    verified = await provider.verify(target, session)
    assert server.messages == []
    sent = await provider.ring(target, verified, "ho_23456789abcd")
    assert sent.outcome == "submitted"
    assert server.messages == ["Check your Demarly inbox."]
    server.mode = "blocked"
    stopped = await provider.ring(target, verified, "ho_23456789abcd")
    assert stopped == BrowserResult("needs_attention", "blocked")
    assert server.messages == ["Check your Demarly inbox."]


async def test_hosted_sign_in_routes_encrypt_and_fence_sessions(
    cloudflare_env, monkeypatch, client, db, tenant, other_tenant, make_link,
):
    link = await make_link(kind="muse")
    agent = await make_agent(tenant, link=link)
    second = await make_agent(tenant, name="Second agent", link=link)
    base = f"/api/doorbell/{agent['public_id']}"
    status = (await client.get(base)).json()
    assert status["hosted_target"] == "muse"
    assert status["status"] == "disconnected"

    session = BrowserSession("https://muse.ai/chat", {"cookies": [{"value": "fake-muse-cookie"}], "origins": []})
    events = []
    ready = False
    ring_outcome = BrowserResult("submitted")

    async def start(self, target):
        events.append(("open", target.name))
        return LiveSetup("browser-1", "tab-1", LIVE_URL)

    async def capture(self, target, browser_id, tab_id):
        events.append(("capture", browser_id, tab_id))
        if not ready:
            raise ChatNotReady("Open the intended signed-in chat.")
        return session

    async def verify(self, target, captured):
        events.append(("verify", target.name))
        assert captured == session
        return captured

    async def close(self, browser_id):
        events.append(("close", browser_id))

    async def ring(self, target, saved, handoff_id):
        events.append(("ring", self.message(handoff_id)))
        assert target.name == "muse"
        assert saved == session
        return ring_outcome

    for name, function in (
        ("start_sign_in", start), ("capture", capture), ("verify", verify), ("close", close), ("ring", ring),
    ):
        monkeypatch.setattr(CloudflareBrowser, name, function)

    response = await client.post(f"{base}/sign-ins")
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    grant = response.json()
    assert set(grant) == {"id", "live_view_url", "expires_at"}
    assert grant["live_view_url"] == LIVE_URL
    setup_id = UUID(grant["id"])
    save = f"{base}/sign-ins/{setup_id}/save"
    assert (await client.post(f"/api/doorbell/{second['public_id']}/sign-ins/{setup_id}/save")).status_code == 404

    owner = await auth.ensure_local_owner()
    foreign = auth.Principal(owner.user_id, other_tenant, owner.email)
    selected = await service.owner_agent(owner.tenant_id, agent["public_id"])
    target = config.target_by_name("muse")
    with pytest.raises(NotFound):
        await hosted_setup.finish(foreign, selected, setup_id, target, CloudflareBrowser())
    with pytest.raises(NotFound):
        await hosted_setup.finish(
            auth.Principal(UUID(int=2), owner.tenant_id, owner.email), selected, setup_id, target, CloudflareBrowser(),
        )
    assert events == [("open", "muse")]
    assert (await client.post(save)).status_code == 409
    assert await service.session_status(tenant, agent["id"]) is None

    ready = True
    assert (await client.post(save)).status_code == 204
    assert (await client.post(save)).status_code == 404
    ciphertext = await db.fetchval(
        "SELECT session_ciphertext FROM doorbell_sessions WHERE tenant_id = $1 AND agent_id = $2", tenant, agent["id"],
    )
    assert "fake-muse-cookie" not in ciphertext
    assert "fake-muse-cookie" in secrets.decrypt(ciphertext)
    assert events[-3:] == [("capture", "browser-1", "tab-1"), ("verify", "muse"), ("close", "browser-1")]
    assert (await client.get(base)).json()["enabled"] is False
    assert "fake-muse-cookie" not in (await client.get(base)).text

    ring_outcome = BrowserResult("uncertain", "unconfirmed")
    test = f"{base}/test-and-enable"
    assert (await client.post(test)).status_code == 409
    assert (await client.get(base)).json()["reason"] == "unconfirmed"

    grant = (await client.post(f"{base}/sign-ins")).json()
    assert (await client.post(f"{base}/sign-ins/{grant['id']}/save")).status_code == 204
    ring_outcome = BrowserResult("submitted")
    first, retry = await asyncio.gather(client.post(test), client.post(test))
    assert first.status_code == retry.status_code == 204
    assert events.count(("ring", config.HOSTED_NUDGE)) == 2  # One failed test, one successful test.
    assert (await client.get(base)).json()["enabled"] is True

    pending = (await client.post(f"{base}/sign-ins")).json()["id"]
    assert (await client.delete(f"{base}/sign-ins/{pending}")).status_code == 204
    assert (await client.delete(f"{base}/session")).status_code == 204
    assert (await client.get(base)).json()["status"] == "disconnected"
    assert (await service.owner_agent(tenant, agent["public_id"]))["enabled"] is False


async def test_expired_setup_is_closed_and_does_not_replace_the_saved_session(
    cloudflare_env, monkeypatch, client, db, tenant, make_link,
):
    closed = []

    async def close(self, browser_id):
        closed.append(browser_id)

    monkeypatch.setattr(CloudflareBrowser, "close", close)
    link = await make_link(kind="muse")
    agent = await make_agent(tenant, link=link)
    owner = await auth.ensure_local_owner()
    setup_id = await db.fetchval(
        """
        INSERT INTO doorbell_sign_ins
            (tenant_id, agent_id, link_id, owner_id, target, browser_id, tab_id, expires_at)
        VALUES ($1, $2, $3, $4, 'muse', 'expired-browser', 'expired-tab', now() - interval '1 minute')
        RETURNING id
        """,
        tenant, agent["id"], link["id"], owner.user_id,
    )
    base = f"/api/doorbell/{agent['public_id']}"
    assert (await client.post(f"{base}/sign-ins/{setup_id}/save")).status_code == 409
    job = await jobs.enqueue(
        "doorbell.expire_sign_in",
        {"agent_id": str(agent["id"]), "setup_id": str(setup_id), "browser_id": "expired-browser"},
        tenant_id=tenant,
    )
    await hosted_setup.expire_sign_in(jobs.Job.from_row(job))
    assert closed == ["expired-browser"]
    assert await service.session_status(tenant, agent["id"]) is None
    assert (await client.post(f"{base}/sign-ins/{setup_id}/save")).status_code == 404
