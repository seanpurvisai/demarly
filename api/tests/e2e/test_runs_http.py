"""Renegotiate live runs through Desk, with actual thread SSE and a fake Hermes gateway."""

from __future__ import annotations

import asyncio
import json
from uuid import UUID

import pytest

from demarly.scripts.smoke import request, wait_for
from tests.adapters.runs_http_fake import Gateway


@pytest.fixture
async def gateway():
    server = Gateway()
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


async def _message(lines, kind):
    async with asyncio.timeout(12):
        async for line in lines:
            if line.startswith("data: "):
                data = json.loads(line[6:])
                msg = data.get("message")
                if msg and msg["kind"] == kind:
                    return msg
    raise AssertionError(f"Thread terminated before sending {kind}.")


async def _create_agent(http, gateway, name, *, timeout=30):
    return await request(
        http,
        "POST",
        "/api/agents",
        json={
            "name": name,
            "adapter_type": "runs_http",
            "adapter_config": {"base_url": gateway.base_url, "timeout_seconds": timeout},
            "secrets": {"api_key": gateway.key},
        },
    )


async def _connect_agent(http, agent):
    path = f"/api/agents/{agent['id']}"
    assert agent["status"] == "offline"
    assert (await request(http, "POST", f"{path}/test"))["ok"]
    assert (await request(http, "GET", path))["status"] == "ready"


@pytest.mark.parametrize(
    ("mode", "marker", "terminal"),
    [
        ("normal", "", "done"),
        ("stop", "[slow]", "cancelled"),
        ("clarify", "[ask]", "done"),
        ("approve", "[approve]", "done"),
        ("stop_waiting", "[ask]", "cancelled"),
        ("lease", "[ask]", "expired"),
        ("timeout", "[ask]", "failed"),
    ],
)
async def test_runs_http_over_desk(live_api, gateway, db, tenant, mode, marker, terminal):
    http = live_api
    if mode == "normal":
        # Let a terminal poll win while the event stream still has transcript frames to deliver.
        gateway.events_delay = 0.6
    agent = await _create_agent(http, gateway, "Hermes", timeout=2 if mode == "timeout" else 30)
    await _connect_agent(http, agent)
    thread = await request(http, "POST", "/api/desk/threads", json={"title": f"Runs {mode}"})
    thread_path = f"/api/desk/threads/{thread['id']}"
    async with http.stream("GET", f"{thread_path}/events?after=0") as stream:
        stream.raise_for_status()
        lines = stream.aiter_lines()
        await request(http, "POST", f"{thread_path}/messages", json={"text": f"@Hermes Review context {marker}"})
        card = await _message(lines, "handoff")
        assert card["data"]["handoff"]["agent_id"] == agent["id"]
        ref = card["data"]["handoff"]["public_id"]
        handoff_path = f"/api/handoffs/{ref}"

        if marker in {"[ask]", "[approve]"}:
            question = await _message(lines, "question")
            assert question["data"]["handoff_id"] == card["data"]["handoff_id"]
            waiting = await request(http, "GET", handoff_path)
            assert waiting["state"] == "needs_input" and waiting["lease_expires_at"]
            assert waiting["question"]["id"] == question["data"]["question_id"]
            if mode == "clarify":
                await request(http, "POST", f"{thread_path}/messages", json={"text": "Use blue"})
            elif mode == "approve":
                # A suspended run must leave capacity for another agent's probe.
                await _connect_agent(http, await _create_agent(http, gateway, "While waiting"))
                answer = await request(http, "POST", f"{handoff_path}/answer", json={"text": "Yes"})
                assert answer["state"] == "working"
            elif mode == "lease":
                await db.execute(
                    "UPDATE handoffs SET lease_expires_at = now() WHERE tenant_id = $1 AND id = $2",
                    tenant,
                    UUID(waiting["id"]),
                )

        if mode in {"stop", "stop_waiting"}:

            async def working():
                row = await request(http, "GET", handoff_path)
                return row if row["state"] in {"working", "needs_input"} else None

            await wait_for(working, "the run to start")
            stopped = await request(http, "POST", f"{handoff_path}/cancel")
            assert stopped["state"] in {"stop_requested", "cancelled"}

        result = await _message(lines, "result")
        assert result["data"]["outcome"] == terminal

    handoff = await request(http, "GET", handoff_path)
    assert handoff["state"] == terminal
    messages = await request(http, "GET", f"{thread_path}/messages")
    assert all(message["kind"] != "choice" for message in messages)
    if terminal == "done":
        assert handoff["usage"]["input_tokens"] == 11
        assert handoff["usage"]["output_tokens"] == 7
        assert handoff["usage"]["cached_tokens"] == 2
        assert handoff["cost_status"] == "unknown"
        assert handoff["cost_usd"] is None
        events = await request(http, "GET", f"{handoff_path}/events")
        kinds = [event["kind"] for event in events]
        assert {"assistant", "tool_call", "tool_result", "usage"} <= set(kinds)
        assert gateway.sse_opens and gateway.status_reads
        if mode in {"clarify", "approve"}:
            assert kinds.count("question") == kinds.count("answer") == 1
            assert kinds.index("question") < kinds.index("answer")
    else:

        async def remote_cancelled():
            return next((run for run in gateway.runs.values() if run.status == "cancelled"), None)

        run = await wait_for(remote_cancelled, "Hermes to stop")
        assert run.id in gateway.stops
    if mode == "clarify":
        assert len(gateway.clarifies) == 1 and gateway.clarifies[0]["answer"] == "Use blue"
        assert "Clarification: Use blue." in handoff["result"]["summary"]
    if mode == "approve":
        assert len(gateway.approvals) == 1 and gateway.approvals[0]["choice"] == "once"
        assert gateway.approvals[0]["execution_generation"] == 7
        # Exercise the next probe against the same live server, before fixture teardown.
        await _connect_agent(http, await _create_agent(http, gateway, "After approval"))

        async def dispatch_done():
            return await db.fetchval(
                """
                SELECT status = 'done' FROM jobs
                WHERE tenant_id = $1 AND kind = 'handoffs.dispatch' AND payload->>'handoff_id' = $2
                """,
                tenant,
                handoff["id"],
            ) or None

        await wait_for(dispatch_done, "the approval dispatch job to finish", seconds=5)
    if mode == "timeout":
        assert "timed out" in handoff["error"]
