from uuid import UUID, uuid4

import pytest

from demarly.features.handoffs import dispatch, managed_runs
from demarly.features.managed_agents.provider import FAKE_STEP_ENV, FakeProvider, ProviderError


async def create_agent(client, drain_jobs, name="Research"):
    response = await client.post(
        "/api/managed-agents",
        headers={"Idempotency-Key": str(uuid4())},
        json={"name": name, "model_id": "demo-grok", "color": "lime"},
    )
    assert response.status_code == 202, response.text
    agent_id = response.json()["agent_id"]
    pending = await client.post("/api/handoffs", json={"agent_id": agent_id, "title": "Too soon"})
    assert pending.status_code == 409, pending.text
    await drain_jobs()
    detail = await client.get(f"/api/agents/{agent_id}")
    assert detail.json()["managed"]["state"] == "ready"
    return agent_id


async def queue_handoff(client, agent_id, thread_id=None):
    response = await client.post(
        "/api/handoffs",
        json={"agent_id": agent_id, "title": "Review our notes", "brief": "Write a summary", "thread_id": thread_id},
    )
    assert response.status_code == 201, response.text
    return UUID(response.json()["id"])


async def test_managed_agent_via_desk(client, db, tenant, drain_jobs, monkeypatch):
    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    monkeypatch.setenv(FAKE_STEP_ENV, "0")
    agent = await create_agent(client, drain_jobs)
    thread = (await client.post("/api/desk/threads", json={"title": "Review"})).json()
    response = await client.post(
        f"/api/desk/threads/{thread['id']}/messages", json={"text": "@Research summarize our notes"}
    )
    assert response.is_success, response.text
    await drain_jobs()
    cards = (await client.get(f"/api/handoffs?thread_id={thread['id']}")).json()
    assert len(cards) == 1 and cards[0]["agent_id"] == agent, cards
    handoff = cards[0]
    assert handoff["state"] == "done", handoff
    assert "demo-grok" in handoff["result"]["summary"]
    result = await client.get(f"/api/handoffs/{handoff['id']}/events")
    events = result.json()
    assert sum(e["kind"] == "result" for e in events) == 1
    assert (
        await db.fetchval(
            "SELECT count(*) FROM managed_agent_runs WHERE tenant_id=$1 AND finished_at IS NOT NULL", tenant
        )
        == 1
    )


@pytest.mark.parametrize("after_recovery_deadline", [False, True])
async def test_lost_start_ack_preserves_model_and_replays_one_result(
    client, db, tenant, other_tenant, drain_jobs, monkeypatch, after_recovery_deadline
):
    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    monkeypatch.setenv(FAKE_STEP_ENV, "0")
    agent = await create_agent(client, drain_jobs)
    thread = (await client.post("/api/desk/threads", json={"title": "Review"})).json()["id"]
    handoff = await queue_handoff(client, agent, thread)
    await dispatch.run_dispatch(tenant, handoff)

    original = FakeProvider.command
    lost = False

    async def command(self, sandbox_id, operation, payload):
        nonlocal lost
        reply = await original(self, sandbox_id, operation, payload)
        if not lost and operation == "start_run":
            lost = True
            raise ProviderError("connection_lost", retryable=True)
        return reply

    monkeypatch.setattr(FakeProvider, "command", command)
    with pytest.raises(ProviderError, match="connection_lost"):
        await managed_runs.sync_once(tenant, handoff)
    assert await managed_runs.sync_once(other_tenant, handoff)
    if after_recovery_deadline:
        await db.execute(
            """
            UPDATE managed_agent_runs SET created_at = now() - interval '16 minutes'
            WHERE tenant_id=$1 AND handoff_id=$2
            """,
            tenant,
            handoff,
        )
    assert (await client.patch(f"/api/managed-agents/{agent}", json={"model_id": "demo-claude"})).is_success
    assert await managed_runs.sync_once(tenant, handoff)
    assert await managed_runs.sync_once(tenant, handoff)
    first = (await client.get(f"/api/handoffs/{handoff}")).json()
    assert first["state"] == "done"
    assert "demo-grok" in first["result"]["summary"]
    events = (await client.get(f"/api/handoffs/{handoff}/events")).json()
    assert sum(e["kind"] == "result" for e in events) == 1

    next_handoff = await queue_handoff(client, agent, thread)
    await drain_jobs()
    second = (await client.get(f"/api/handoffs/{next_handoff}")).json()
    assert second["state"] == "done"
    assert "demo-claude" in second["result"]["summary"]
    sessions = await db.fetch(
        "SELECT session_id, config_revision FROM managed_agent_runs WHERE tenant_id=$1 ORDER BY config_revision",
        tenant,
    )
    assert [r["config_revision"] for r in sessions] == [1, 2]
    assert sessions[0]["session_id"] != sessions[1]["session_id"]


async def test_managed_cancel_when_start_reply_is_lost(client, db, tenant, drain_jobs, monkeypatch):
    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    monkeypatch.setenv(FAKE_STEP_ENV, "20")
    agent = await create_agent(client, drain_jobs)
    handoff = await queue_handoff(client, agent)
    await dispatch.run_dispatch(tenant, handoff)
    original = FakeProvider.command

    async def command(self, sandbox_id, operation, payload):
        reply = await original(self, sandbox_id, operation, payload)
        if operation == "start_run":
            raise ProviderError("connection_lost", retryable=True)
        return reply

    monkeypatch.setattr(FakeProvider, "command", command)
    with pytest.raises(ProviderError, match="connection_lost"):
        await managed_runs.sync_once(tenant, handoff)
    blocked_stop = await client.post(f"/api/managed-agents/{agent}/stop")
    assert blocked_stop.status_code == 409
    cancelled = await client.post(f"/api/handoffs/{handoff}/cancel")
    assert cancelled.json()["state"] == "cancelled", cancelled.text
    receipt = await db.fetchrow(
        "SELECT acknowledged_at,finished_at FROM managed_agent_runs WHERE tenant_id=$1 AND handoff_id=$2",
        tenant,
        handoff,
    )
    assert receipt["acknowledged_at"] is None and receipt["finished_at"] is not None
    await drain_jobs()


async def reply_with(client, drain_jobs, monkeypatch, tenant, events):
    """Run one handoff whose runtime journal is exactly `events` ((kind, text), ...)."""
    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    monkeypatch.setenv(FAKE_STEP_ENV, "0")
    agent = await create_agent(client, drain_jobs)
    handoff = await queue_handoff(client, agent)
    await dispatch.run_dispatch(tenant, handoff)
    original = FakeProvider.command
    starts = []

    async def command(self, sandbox_id, operation, payload):
        if operation == "start_run":
            starts.append(payload["run_id"])
        if operation != "read_run_events":
            return await original(self, sandbox_id, operation, payload)
        frames = [{"seq": i, "kind": kind, "text": text} for i, (kind, text) in enumerate(events, 1)]
        return {"found": True, "events": frames, "state": "done"}

    monkeypatch.setattr(FakeProvider, "command", command)
    assert await managed_runs.sync_once(tenant, handoff)
    assert await managed_runs.sync_once(tenant, handoff)
    assert len(starts) == 1, "a finished run is never started again"
    detail = (await client.get(f"/api/handoffs/{handoff}")).json()
    return detail, (await client.get(f"/api/handoffs/{handoff}/events")).json()


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ("model_auth_failed: 401 <b>private detail</b>", "API key"),
        ("model_credits_exhausted: 402 private detail", "out of credits"),
        ("model_content_refused: private detail", "content filter"),
        ("model_output_limit: private detail", "output limit"),
        ("model_error: private detail", "may still have been billed"),
        ("interrupted by a runtime restart", "restarted during the run"),
        ("unknown_code: private detail", managed_runs._RUN_FAILED),
    ],
)
async def test_failed_run_explains_itself_without_provider_text(
    client, tenant, drain_jobs, monkeypatch, failure, expected
):
    detail, events = await reply_with(
        client, drain_jobs, monkeypatch, tenant, [("assistant", "Useful start"), ("failed", failure)]
    )
    assert detail["state"] == "failed" and detail["result"] is None
    assert expected in detail["error"]
    assert "private detail" not in str(detail) + str(events)
    assert [e["data"]["text"] for e in events if e["kind"] == "assistant"] == ["Useful start"]


@pytest.mark.parametrize("extra", [0, 1])
async def test_long_result_is_marked_when_shortened(client, tenant, drain_jobs, monkeypatch, extra):
    limit = managed_runs.TEXT_LIMIT
    text = "[Incomplete: cut off]\n\n".ljust(limit + extra, "x")
    detail, events = await reply_with(
        client, drain_jobs, monkeypatch, tenant, [("assistant", text[:20_000]), ("result", text)]
    )
    summary = detail["result"]["summary"]
    assert detail["state"] == "done"
    assert len(summary) == limit
    if extra:
        assert summary.startswith(managed_runs.SHORTENED_RESULT + "[Incomplete: cut off]")
    else:
        assert summary == text
    assert [e["data"]["text"] for e in events if e["kind"] == "result"] == [summary]


async def test_run_input_carries_the_whole_brief(client, db, tenant, drain_jobs, monkeypatch):
    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    monkeypatch.setenv(FAKE_STEP_ENV, "0")
    agent = await create_agent(client, drain_jobs)
    brief = "x" * 39_980 + " Final instruction."
    response = await client.post("/api/handoffs", json={"agent_id": agent, "title": "Long", "brief": brief})
    assert response.status_code == 201, response.text
    handoff = UUID(response.json()["id"])
    await dispatch.run_dispatch(tenant, handoff)
    stored = await db.fetchval(
        "SELECT input FROM managed_agent_runs WHERE tenant_id=$1 AND handoff_id=$2", tenant, handoff
    )
    assert brief in stored
    await drain_jobs()
    assert (await client.get(f"/api/handoffs/{handoff}")).json()["state"] == "done"


# 4-byte and 2-byte characters: both are under every character limit and over the runtime's byte limit.
@pytest.mark.parametrize(("brief", "summary"), [("\U0001f600" * 16_000, "\U0001f600" * 1_000), ("\u00e9" * 40_000, "")])
async def test_oversized_handoff_fails_at_once_and_frees_the_queue(
    client, db, tenant, other_tenant, drain_jobs, monkeypatch, brief, summary
):
    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    monkeypatch.setenv(FAKE_STEP_ENV, "0")
    agent = await create_agent(client, drain_jobs)
    response = await client.post("/api/handoffs", json={"agent_id": agent, "title": "Large", "brief": brief})
    assert response.status_code == 201, response.text
    large = UUID(response.json()["id"])
    await db.execute(
        "UPDATE handoffs SET context=$3 WHERE tenant_id=$1 AND id=$2",
        tenant,
        large,
        {"thread_summary": summary},
    )
    follower = await queue_handoff(client, agent)
    await dispatch.run_dispatch(tenant, large)
    assert await managed_runs.sync_once(other_tenant, large)
    assert (await client.get(f"/api/handoffs/{large}")).json()["state"] == "queued"
    assert await managed_runs.sync_once(tenant, large)
    detail = (await client.get(f"/api/handoffs/{large}")).json()
    assert detail["state"] == "failed"
    assert "too large" in detail["error"] and "64 KB" in detail["error"]
    assert await db.fetchval("SELECT count(*) FROM usage_events WHERE tenant_id=$1", tenant) == 0
    await drain_jobs()
    assert (await client.get(f"/api/handoffs/{follower}")).json()["state"] == "done"


@pytest.mark.parametrize(
    ("error", "ends"),
    [
        (ProviderError("model_not_allowed"), True),
        (ProviderError("credential_missing"), True),
        (ProviderError("credential_missing", retryable=True), False),
        (ProviderError("config_invalid", ambiguous=True), False),
        (ProviderError("runtime_draining"), False),
        (ProviderError("run_conflict"), False),
        (ProviderError("billing_required"), False),
        (ProviderError("network_error", retryable=True, ambiguous=True), False),
    ],
)
async def test_only_a_definite_refusal_ends_the_handoff_early(client, db, tenant, drain_jobs, monkeypatch, error, ends):
    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    monkeypatch.setenv(FAKE_STEP_ENV, "0")
    agent = await create_agent(client, drain_jobs)
    handoff = await queue_handoff(client, agent)
    await dispatch.run_dispatch(tenant, handoff)
    original = FakeProvider.command

    async def command(self, sandbox_id, operation, payload):
        if operation == "start_run":
            raise error
        return await original(self, sandbox_id, operation, payload)

    with monkeypatch.context() as patch:
        patch.setattr(FakeProvider, "command", command)
        if ends:
            assert await managed_runs.sync_once(tenant, handoff)
        else:
            with pytest.raises(ProviderError):
                await managed_runs.sync_once(tenant, handoff)
    finished = await db.fetchval(
        "SELECT finished_at FROM managed_agent_runs WHERE tenant_id=$1 AND handoff_id=$2", tenant, handoff
    )
    detail = (await client.get(f"/api/handoffs/{handoff}")).json()
    if ends:
        assert finished is not None and detail["state"] == "failed"
        assert detail["error"] == managed_runs._REFUSALS[error.code]
        return
    assert finished is None and detail["state"] == "queued"
    await managed_runs.sync_once(tenant, handoff)  # The same receipt still completes once the fault clears.
    assert (await client.get(f"/api/handoffs/{handoff}")).json()["state"] == "done"
