import asyncio

import httpx

from fake_agents.mailbox_agent import MailboxAgent, create_app

from .stub_mcp_server import Handoff, StubMailbox

NAME = "Fixture bot"
HEADERS = {"Authorization": "Bearer wake-key"}


def webhook(kind="inbox_updated", **overrides):
    return {
        "schema": "demarly.wake.v1",
        "kind": kind,
        "link": "lnk_stub",
        "agent": NAME,
        "handoff": "ho_test",
        "correlation": "corr_test",
        **overrides,
    }


async def wait_for_state(handoff, state):
    async with asyncio.timeout(5):
        while handoff.state != state:
            await asyncio.sleep(0.02)


async def test_wake_happy_path_filters_agent_and_paginates(serve):
    other = Handoff("ho_other", "Another bot", "Do not touch")
    first = Handoff("ho_test", NAME, "[kb] Summarize a record")
    second = Handoff("ho_next", NAME, "One more job")
    stub = StubMailbox([other, first, second], page_size=1)
    async with serve(stub.app("link-token")) as mcp:
        agent = MailboxAgent(f"{mcp}/mcp/l/lnk_stub", "link-token", NAME)
        async with (
            serve(create_app(agent, "wake-key")) as listener,
            httpx.AsyncClient(base_url=listener, trust_env=False) as client,
        ):
            assert (await client.post("/wake", json=webhook())).status_code == 401
            bad_target = await client.post(
                "/wake", headers=HEADERS, json=webhook(agent=other.agent)
            )
            assert bad_target.status_code == 404
            oversized = await client.post(
                "/wake", headers=HEADERS, json=webhook(correlation="x" * 4096)
            )
            assert oversized.status_code == 413
            content = await client.post(
                "/wake", headers=HEADERS, json=webhook(brief="Private text")
            )
            assert content.status_code == 422
            assert not stub.calls
            assert (
                await client.post("/wake", headers=HEADERS, json=webhook("verify"))
            ).status_code == 200
            assert stub.calls == [("demarly_whoami", {})]
            assert (await client.post("/wake", headers=HEADERS, json=webhook())).status_code == 200
            await wait_for_state(second, "done")
            assert (
                await client.post("/wake", headers=HEADERS, json=webhook("revoked"))
            ).status_code == 200
            assert (await client.post("/wake", headers=HEADERS, json=webhook())).status_code == 410

    assert stub.calls[1:4] == [
        ("handoff_inbox", {"agent": NAME}),
        ("handoff_read", {"id": first.id}),
        ("handoff_accept", {"id": first.id}),
    ]
    assert first.state == "done"
    assert first.result["citations"] == ["stub-citation"]
    assert len(first.progress) == 3
    assert other.state == "sent"
    assert not any(args.get("id") == other.id for _, args in stub.calls)
    assert ("handoff_inbox", {"agent": NAME, "after": "2"}) in stub.calls


async def test_ask_waits_and_resumes_from_follow_up(serve):
    handoff = Handoff("ho_test", NAME, "[ask] Add the requested detail")
    queued = Handoff("ho_next", NAME, "Work after the question")
    stub = StubMailbox([handoff, queued])
    async with serve(stub.app("link-token")) as mcp:
        agent = MailboxAgent(f"{mcp}/mcp/l/lnk_stub", "link-token", NAME)
        async with serve(create_app(agent, "wake-key", poll=0.05)):
            await wait_for_state(handoff, "needs_input")
            async with asyncio.timeout(3):
                while stub.calls.count(("handoff_read", {"id": handoff.id})) < 2:
                    await asyncio.sleep(0.02)
            assert queued.state == "sent"
            assert handoff.result is None
            handoff.answer = "Include the blue folder"
            await wait_for_state(handoff, "done")
            await wait_for_state(queued, "done")

    assert "Include the blue folder" in handoff.result["summary"]
    assert sum(name == "handoff_ask" for name, _ in stub.calls) == 1
    assert stub.calls.count(("handoff_accept", {"id": handoff.id})) == 1


async def test_scripted_fail_and_slow_progress(serve):
    handoff = Handoff("ho_test", NAME, "[slow] [fail] Simulate an error")
    stub = StubMailbox([handoff])
    async with serve(stub.app("link-token")) as mcp:
        agent = MailboxAgent(f"{mcp}/mcp/l/lnk_stub", "link-token", NAME, slow_step=0.01)
        async with serve(create_app(agent, "wake-key", poll=0.05)):
            await wait_for_state(handoff, "failed")

    assert handoff.error == "Scripted mailbox failure"
    assert handoff.result is None
    assert handoff.progress[-1] == "Simulated work step 4 of 4"
    assert stub.calls.count(("handoff_fail", {"id": handoff.id, "error": handoff.error})) == 1
