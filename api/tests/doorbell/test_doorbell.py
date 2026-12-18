"""Real Chromium, a local chat server, the mailbox dispatch job and real Postgres."""

import asyncio
import importlib.util
from collections.abc import Iterator
from pathlib import Path
from threading import Thread
from uuid import UUID

import pytest

from demarly import secrets
from demarly.errors import NotFound
from demarly.features.doorbell import service
from demarly.features.doorbell.browser import TARGETS, BrowserSession, Target, nudge_text
from demarly.features.doorbell.local import capture_session, open_page
from demarly.features.handoffs.service import create_handoff
from demarly.features.handoffs.tools import (
    FinishArgs,
    FinishResult,
    IdArgs,
    InboxArgs,
    handoff_accept,
    handoff_finish,
    handoff_inbox,
)
from tests.agents.test_connect import BASE, create, mint, tool
from tests.handoffs.support import events_of, link_ctx, make_agent, row_of


@pytest.fixture
def chat(monkeypatch) -> Iterator[tuple]:
    script = Path(__file__).resolve().parents[3] / "tools/fake_agents/src/fake_agents/doorbell_chat.py"
    spec = importlib.util.spec_from_file_location("doorbell_chat", script)
    assert spec and spec.loader
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    server = fixture.ChatServer(0)
    target = Target(
        "fake",
        server.url,
        r"/chat",
        "#chat-input",
        "#send",
        "#signed-in",
        "#sign-in",
        "#challenge",
        "#two-factor",
    )
    monkeypatch.setitem(TARGETS, target.name, target)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, target
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


async def _sign_in(target: Target) -> BrowserSession:
    async with open_page() as page:
        await page.goto(target.entry_url, wait_until="domcontentloaded", timeout=15_000)
        async with page.expect_response(lambda r: r.url.endswith("/login") and r.status == 303, timeout=20_000):
            await page.locator("#sign-in").click(timeout=15_000)
        await page.locator("#signed-in").wait_for(timeout=20_000)
        return await capture_session(page, target)


async def _handoff(tenant, agent, drain_jobs) -> dict:
    created = await create_handoff(
        tenant,
        agent_id=agent["id"],
        title="Private task title",
        brief="Never send this body to the chat.",
        context={"thread_summary": "Never send this context to the chat."},
    )
    await drain_jobs()
    return await row_of(tenant, created["id"])


async def test_mailbox_rings_once_and_falls_back_after_session_expiry(
    chat,
    client,
    db,
    tenant,
    other_tenant,
    make_link,
    drain_jobs,
):
    server, target = chat
    link = await make_link(kind="grok")
    agent = await make_agent(tenant, link=link)
    session = await _sign_in(target)
    with pytest.raises(NotFound):
        await service.save_session(other_tenant, agent["id"], link["id"], target, session, expected_revision=None)
    await service.save_session(tenant, agent["id"], link["id"], target, session, expected_revision=None)
    assert await service.enable(tenant, agent["id"])
    assert not await service.enable(other_tenant, agent["id"])
    ciphertext = await db.fetchval(
        "SELECT session_ciphertext FROM doorbell_sessions WHERE tenant_id = $1 AND agent_id = $2",
        tenant,
        agent["id"],
    )
    assert server.session in secrets.decrypt(ciphertext)
    assert server.session not in ciphertext

    handoff = await _handoff(tenant, agent, drain_jobs)
    assert (handoff["state"], handoff["wake_status"]) == ("sent", "delivered")
    assert server.messages == [nudge_text(handoff["public_id"])]
    duplicate, foreign = await asyncio.gather(
        service.ring(tenant, agent["id"], link["id"], handoff["id"]),
        service.ring(other_tenant, agent["id"], link["id"], handoff["id"]),
    )
    assert duplicate.outcome == "submitted"
    assert foreign.outcome == "needs_attention"
    assert len(server.messages) == 1
    mcp = link_ctx(link)
    assert (await handoff_accept(mcp, IdArgs(id=handoff["public_id"])))["state"] == "accepted"
    result = await handoff_finish(
        mcp,
        FinishArgs(
            id=handoff["public_id"],
            result=FinishResult(summary="Result delivered through MCP."),
        ),
    )
    assert result["state"] == "done"

    server.session = "expired-by-site"
    expired = await _handoff(tenant, agent, drain_jobs)
    assert (expired["state"], expired["wake_status"]) == ("sent", "rejected")
    inbox = await handoff_inbox(mcp, InboxArgs(agent=agent["public_id"]))
    assert [item["id"] for item in inbox["items"]] == [expired["public_id"]]
    assert len(server.messages) == 1
    events = await events_of(tenant, expired["id"])
    assert any("needs your attention" in event["data"].get("text", "") for event in events)

    status_path = f"/api/doorbell/{agent['public_id']}"
    response = await client.get(status_path)
    assert response.json() == {
        "status": "needs_attention",
        "target": "fake",
        "reason": "sign_in",
        "fallback": "inbox_check",
        "has_screenshot": True,
    }
    response = await client.get(f"{status_path}/screenshot")
    assert response.headers["cache-control"] == "no-store"
    assert response.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert await service.screenshot(other_tenant, agent["id"]) is None
    assert await service.revoke(other_tenant, agent["id"]) is None
    revoked = await service.revoke(tenant, agent["id"])
    assert revoked and service.decode_session(revoked).chat_url == session.chat_url
    assert (await client.get(status_path)).json()["status"] == "disconnected"
    assert (await client.get(f"{status_path}/screenshot")).status_code == 404


@pytest.mark.parametrize(
    ("mode", "reason"),
    [
        ("blocked", "blocked"),
        ("challenge", "blocked"),
        ("two_factor", "two_factor"),
        ("ui_changed", "ui_changed"),
    ],
)
async def test_browser_failure_stops_subsequent_wakes_and_leaves_mcp_inbox_open(
    chat,
    client,
    tenant,
    make_link,
    drain_jobs,
    mode,
    reason,
):
    server, target = chat
    link = await make_link(kind="grok")
    agent = await make_agent(tenant, link=link, adapter_config={"max_active_handoffs": 2})
    await service.save_session(tenant, agent["id"], link["id"], target, await _sign_in(target), expected_revision=None)
    assert await service.enable(tenant, agent["id"])
    server.mode = mode
    started_at = server.chat_visits
    first = await _handoff(tenant, agent, drain_jobs)
    assert (first["state"], first["wake_status"]) == ("sent", "rejected")
    assert server.chat_visits > started_at
    status = await service.session_status(tenant, agent["id"])
    assert status["attention"] == reason
    after_first = server.chat_visits
    second = await _handoff(tenant, agent, drain_jobs)
    assert (second["state"], second["wake_status"]) == ("sent", "rejected")
    assert server.chat_visits == after_first
    assert not server.messages
    inbox = await handoff_inbox(link_ctx(link), InboxArgs(agent=agent["public_id"]))
    assert [item["id"] for item in inbox["items"]] == [first["public_id"], second["public_id"]]


async def test_shared_attempt_proves_browser_wake_separately(chat, client, tenant, drain_jobs):
    server, target = chat
    attempt = await create(client, "claude_duet")
    token = await mint(client, attempt)
    await tool(client, attempt, token, "demarly_register")
    path = f"{BASE}/{attempt['id']}"
    current = (await client.get(path)).json()
    choice = {"mode": "wakes_via_browser"}
    assert (await client.post(f"{path}/delivery", json=choice)).status_code == 409
    agent_id, link_id = UUID(current["agent_id"]), UUID(attempt["link_id"])
    await service.save_session(tenant, agent_id, link_id, target, await _sign_in(target), expected_revision=None)
    response = await client.post(f"{path}/delivery", json=choice)
    assert response.status_code == 200, response.text
    testing = response.json()
    assert testing["phase"] == "testing_wake"
    await drain_jobs()
    assert len(server.messages) == 1
    assert (await client.get(path)).json()["phase"] == "testing_wake"
    handoff = server.messages[0].rsplit(" ", 1)[-1].rstrip(".")
    await tool(client, attempt, token, "handoff_accept", id=handoff)
    await tool(client, attempt, token, "handoff_finish", id=handoff, result={"summary": testing["delivery_check_id"]})
    proven = (await client.get(path)).json()
    assert (proven["phase"], proven["delivery_mode"]) == ("connected", "wakes_via_browser")
    await service.revoke(tenant, agent_id)
    fallback = (await client.get(path)).json()
    assert (fallback["delivery_mode"], fallback["error_code"]) == ("checks_when_asked", "doorbell_unavailable")
