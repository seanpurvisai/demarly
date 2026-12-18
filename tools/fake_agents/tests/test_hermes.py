import asyncio
import json

import httpx
import pytest

from fake_agents.hermes_server import create_app


@pytest.fixture
async def hermes(serve):
    async with (
        serve(create_app("devkey", step=0.03, slow_step=0.25, keepalive=0.08)) as url,
        httpx.AsyncClient(
            base_url=url, headers={"Authorization": "Bearer devkey"}, trust_env=False, timeout=3
        ) as client,
    ):
        yield client


async def frames(response):
    event_id = None
    async for line in response.aiter_lines():
        assert not line.startswith("event:")
        if line.startswith("id: "):
            event_id = int(line.removeprefix("id: "))
        elif line.startswith("data: "):
            data = json.loads(line.removeprefix("data: "))
            assert data.get("seq") == event_id
            assert data["run_id"].startswith("run_") and isinstance(data["timestamp"], float)
            yield data["event"], data
            event_id = None
        elif line.startswith(":"):
            yield "comment", line


async def submit(client, input, **kwargs):
    response = await client.post("/v1/runs", json={"input": input, **kwargs})
    assert response.status_code == 202
    body = response.json()
    assert body == {"run_id": body["run_id"], "status": "started", "replayed": False}
    return f"/v1/runs/{body['run_id']}"


async def test_run_status_sse_and_session(hermes):
    assert (await hermes.get("/health")).json()["platform"] == "hermes-agent"
    advertised = (await hermes.get("/v1/capabilities")).json()
    assert all(
        advertised["features"][name]
        for name in ("run_submission", "run_status", "run_events_sse", "run_stop", "run_approval_response")
    )
    assert advertised["endpoints"]["run_events"] == {"method": "GET", "path": "/v1/runs/{run_id}/events"}
    path = await submit(hermes, "Reply with a list", instructions="Be brief", model="requested-model")
    async with hermes.stream("GET", f"{path}/events") as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        events = [(name, data) async for name, data in frames(response) if name != "comment"]

    assert events[0][0] == "tool.started" and events[0][1]["seq"] == 0
    assert events[0][1]["tool"] == "fake_lookup" and events[0][1]["preview"] == "local facts"
    assert events[1][0] == "tool.completed" and events[1][1]["error"] is False
    terminal_name, terminal = events[-1]
    assert terminal_name == "run.completed" and "session_id" not in terminal
    final = (await hermes.get(path)).json()
    assert final["object"] == "hermes.run" and final["status"] == "completed"
    assert final["session_id"] == final["run_id"]
    assert terminal["usage"] == final["usage"] and terminal["runtime"] == final["runtime"]
    assert final["model"] == final["runtime"]["model"] == "requested-model"
    assert final["runtime"]["provider"] == "fake"
    assert "Reply with a list" in final["output"]
    assert "Prior turns: 0" in final["output"]
    assert "".join(data["delta"] for name, data in events if name == "message.delta") == final["output"]
    assert final["usage"]["input_tokens"] > 0 and "cache_read_tokens" not in final["usage"]
    assert "cost_usd" not in final and "cost_usd" not in terminal

    resumed = await submit(hermes, "Continue", session_id=final["session_id"])
    async with hermes.stream("GET", f"{resumed}/events", headers={"Last-Event-ID": "0"}) as response:
        replay = [(name, data) async for name, data in frames(response) if name != "comment"]
    assert replay[0][0] == "tool.completed" and replay[0][1]["seq"] == 1
    assert "Prior turns: 1" in replay[-1][1]["output"]


async def test_idempotent_submission_is_atomic(hermes):
    headers = {"Idempotency-Key": "client-attempt-1"}
    inputs = [
        {"input": "Same", "session_id": "continuity"},
        {"session_id": "continuity", "input": "Same"},
    ]
    first, second = await asyncio.gather(
        *(hermes.post("/v1/runs", headers=headers, json=body) for body in inputs)
    )
    assert first.status_code == second.status_code == 202
    assert first.json()["run_id"] == second.json()["run_id"]
    assert sorted(r.json()["replayed"] for r in (first, second)) == [False, True]
    assert sum(r.headers.get("Idempotency-Replayed") == "true" for r in (first, second)) == 1
    await hermes.get(f"/v1/runs/{first.json()['run_id']}/events")
    replay = await hermes.post("/v1/runs", headers=headers, json=inputs[0])
    assert replay.json() == {"run_id": first.json()["run_id"], "status": "completed", "replayed": True}
    conflict = await hermes.post(
        "/v1/runs", headers=headers, json={**inputs[0], "instructions": "Changed"}
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "idempotency_key_conflict"
    resumed = await submit(hermes, "Continue", session_id="continuity")
    response = await hermes.get(f"{resumed}/events")
    assert "Prior turns: 1" in response.text


async def test_stop_with_an_open_stream(hermes):
    path = await submit(hermes, "[slow] Stop this")
    async with hermes.stream("GET", f"{path}/events") as response:
        stream = frames(response)
        async for name, _ in stream:
            if name == "tool.started":
                break
        assert (await hermes.get(path)).json()["status"] == "running"
        stopped = (await hermes.post(f"{path}/stop")).json()
        assert stopped["status"] == "stopping" and stopped["run_id"] == path.rsplit("/", 1)[1]
        remaining = [name async for name, _ in stream if name != "comment"]
    assert remaining == ["run.cancelled"]
    final = (await hermes.get(path)).json()
    assert final["status"] == "cancelled"
    assert (await hermes.post(f"{path}/stop")).json() == final


@pytest.mark.parametrize("choice", ["once", "deny"])
async def test_gates_and_keepalive(hermes, choice):
    path = await submit(hermes, "[ask] [approve] Look up local facts")
    async with hermes.stream("GET", f"{path}/events") as response:
        stream = frames(response)
        assert (await anext(stream)) == ("comment", ": open")
        name, gate = await anext(stream)
        assert name == "clarify.request"
        assert (await anext(stream)) == ("comment", ": keepalive")
        controls = (await hermes.get(path)).json()["pending_controls"]
        assert controls[0]["prompt_id"] == gate["prompt_id"]
        reply = {
            "request_id": gate["prompt_id"], "execution_generation": gate["execution_generation"], "answer": "Blue",
        }
        bad = await hermes.post(f"{path}/clarify", json={**reply, "execution_generation": 78})
        assert bad.status_code == 409 and bad.json()["error"]["code"] == "stale_generation"
        accepted = await hermes.post(f"{path}/clarify", json=reply)
        assert accepted.status_code == 200 and accepted.json()["prompt_id"] == gate["prompt_id"]
        async for name, gate in stream:
            if name == "approval.request":
                break
        assert (await hermes.get(path)).json()["status"] == "waiting_for_approval"
        bad = await hermes.post(f"{path}/approval", json={"request_id": gate["prompt_id"], "approved": True})
        assert bad.status_code == 400
        accepted = await hermes.post(
            f"{path}/approval",
            json={"request_id": gate["prompt_id"], "execution_generation": gate["execution_generation"], "choice": choice},
        )
        assert accepted.status_code == 200 and accepted.json()["status"] == "resolved"
        remaining = [(name, data) async for name, data in stream if name != "comment"]
    tool = next(data for name, data in remaining if name == "tool.completed")
    assert tool["error"] == (choice == "deny")
    assert remaining[-1][0] == "run.completed"
    assert "Clarification: Blue" in remaining[-1][1]["output"]


async def test_scripted_failure(hermes):
    path = await submit(hermes, "[fail] Fail on cue")
    async with hermes.stream("GET", f"{path}/events") as response:
        events = [(name, data) async for name, data in frames(response) if name != "comment"]
    assert events[-1][0] == "run.failed"
    assert events[-1][1]["error"] == "Scripted Hermes failure"
    assert (await hermes.get(path)).json()["status"] == "failed"


async def test_rejects_missing_and_wrong_bearer_keys_except_on_health(hermes):
    routes = [
        ("GET", "/v1/capabilities"),
        ("POST", "/v1/runs"),
        ("GET", "/v1/runs/unknown"),
        ("GET", "/v1/runs/unknown/events"),
        ("POST", "/v1/runs/unknown/stop"),
        ("POST", "/v1/runs/unknown/approval"),
        ("POST", "/v1/runs/unknown/clarify"),
    ]
    async with httpx.AsyncClient(base_url=hermes.base_url, trust_env=False) as client:
        assert (await client.get("/health")).status_code == 200
        assert (await client.get("/v1/health")).status_code == 200
        for method, path in routes:
            response = await client.request(method, path, headers={"Authorization": "Bearer wrong"})
            assert response.status_code == 401
            assert response.json()["error"]["code"] == "gateway_auth_failed"
