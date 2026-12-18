"""Events through real LISTEN/NOTIFY: fan-out, isolation, transactions, pointer mode, reconnect, SSE."""

from __future__ import annotations

import asyncio
import json
import socket
from contextlib import aclosing
from uuid import uuid4

import httpx
import pytest
import uvicorn
from fastapi import Request

from demarly import events
from demarly.events import Event, SubscriptionClosed, publish, sse_events, subscription


async def _next(sub: events.Subscription, timeout: float = 5.0) -> Event:
    return await sub.get(timeout=timeout)


async def _assert_silent(sub: events.Subscription, seconds: float = 0.25) -> None:
    with pytest.raises(TimeoutError):
        await sub.get(timeout=seconds)


def _decode(frame) -> dict:
    """Parse one encoded SSE frame into {id, event, data, retry, comment}."""
    out: dict = {}
    for line in frame.encode().decode("utf-8").splitlines():
        if line.startswith(":"):
            out["comment"] = line[1:].strip()
        elif ": " in line:
            key, value = line.split(": ", 1)
            out[key] = value
    if "data" in out:
        out["data"] = json.loads(out["data"])
    return out


# --- publish / subscribe --------------------------------------------------------------------


async def test_round_trip_through_postgres_notify(db, tenant, event_hub):
    thread_id = uuid4()
    topic = events.thread_topic(thread_id)
    async with subscription(tenant, [topic, "tenant"]) as sub:
        await publish(tenant, topic, {"message": {"id": thread_id, "body": "hi ✓"}}, event="message", seq=7)
        await publish(tenant, "tenant", {"agent_id": "a1", "status": "working"}, event="agent.status")
        first, second = await _next(sub), await _next(sub)
    assert first == Event(tenant, topic, "message", {"message": {"id": str(thread_id), "body": "hi ✓"}}, 7)
    assert (second.topic, second.event, second.payload, second.seq) == (
        "tenant",
        "agent.status",
        {"agent_id": "a1", "status": "working"},
        None,
    )
    assert not first.control


async def test_identical_events_are_all_delivered_in_order(db, tenant, event_hub):
    async with subscription(tenant, ["tenant"]) as sub:
        async with db.transaction():  # Postgres would fold identical payloads inside one transaction
            for _ in range(3):
                await publish(tenant, "tenant", {"same": True})
        for i in range(20):
            await publish(tenant, "tenant", {"i": i})
        received = [await _next(sub) for _ in range(23)]
    assert [e.payload for e in received[:3]] == [{"same": True}] * 3
    assert [e.payload["i"] for e in received[3:]] == list(range(20))


async def test_subscribers_only_get_their_tenant_and_topics(db, tenant, other_tenant, event_hub):
    async with (
        subscription(tenant, ["tenant"]) as mine,
        subscription(other_tenant, ["tenant", "thread:x"]) as theirs,
        subscription(tenant, ["thread:x"]) as my_thread,
    ):
        await publish(other_tenant, "tenant", {"secret": "theirs"})
        await publish(other_tenant, "thread:x", {"secret": "their thread"})
        await publish(tenant, "tenant", {"mine": True})

        assert (await _next(mine)).payload == {"mine": True}
        await _assert_silent(mine)
        await _assert_silent(my_thread)  # same topic name, other tenant: nothing
        got = [await _next(theirs), await _next(theirs)]
        assert [e.payload for e in got] == [{"secret": "theirs"}, {"secret": "their thread"}]
        assert all(e.tenant_id == other_tenant for e in got)


async def test_publish_follows_the_transaction(db, tenant, event_hub):
    async with subscription(tenant, ["tenant"]) as sub:
        with pytest.raises(RuntimeError):
            async with db.transaction():
                await publish(tenant, "tenant", {"n": "rolled back"})
                raise RuntimeError("abort")
        async with db.transaction():
            await publish(tenant, "tenant", {"n": "committed"})
            await _assert_silent(sub, 0.15)  # not delivered before commit
        assert (await _next(sub)).payload == {"n": "committed"}
        await _assert_silent(sub, 0.15)


async def test_large_payload_goes_through_the_outbox_pointer(db, tenant, other_tenant, event_hub):
    big = {"text": "é" * 20_000, "items": list(range(500))}  # far over NOTIFY's 8000 bytes
    async with subscription(tenant, ["handoff:h1"]) as sub, subscription(other_tenant, ["handoff:h1"]) as theirs:
        await publish(tenant, "handoff:h1", big, event="assistant", seq=3)
        event = await _next(sub)
        assert event.payload == big and (event.event, event.seq) == ("assistant", 3)
        await _assert_silent(theirs, 0.15)
    assert await db.fetchval("SELECT count(*) FROM event_outbox WHERE tenant_id = $1", tenant) == 1

    # Just under the limit stays inline; a rolled-back large publish leaves no outbox row.
    await publish(tenant, "tenant", {"text": "x" * 6000})
    assert await db.fetchval("SELECT count(*) FROM event_outbox") == 1
    with pytest.raises(RuntimeError):
        async with db.transaction():
            await publish(tenant, "tenant", big)
            raise RuntimeError("abort")
    assert await db.fetchval("SELECT count(*) FROM event_outbox") == 1


async def test_subscribe_generator_yields_events(db, tenant, event_hub):
    received: list[Event] = []

    async def consume() -> None:
        # aclosing: leaving the loop early closes the generator (and its subscription) right away.
        async with aclosing(events.subscribe(tenant, ["tenant"])) as stream:
            async for event in stream:
                received.append(event)
                if len(received) == 2:
                    return

    task = asyncio.create_task(consume())
    await asyncio.sleep(0.05)  # let the generator subscribe
    await publish(tenant, "tenant", {"n": 1})
    await publish(tenant, "tenant", {"n": 2})
    await asyncio.wait_for(task, 5)
    assert [e.payload["n"] for e in received] == [1, 2]
    assert not event_hub._subscriptions  # the subscription was removed when the generator finished


async def test_listener_reconnects_and_tells_subscribers_to_resync(db, tenant, event_hub):
    async with subscription(tenant, ["tenant"]) as sub:
        await publish(tenant, "tenant", {"n": "before"})
        assert (await _next(sub)).payload == {"n": "before"}

        reconnects = event_hub.reconnects
        pid = event_hub.listener_pid
        assert pid is not None
        await db.execute("SELECT pg_terminate_backend($1)", pid)  # the LISTEN connection drops

        resync = await _next(sub, timeout=10)
        assert resync.control and resync.event == events.RESYNC
        assert resync.payload == {"reason": "listener_reconnected"}
        assert event_hub.reconnects == reconnects + 1 and event_hub.listener_pid != pid

        await publish(tenant, "tenant", {"n": "after"})
        assert (await _next(sub)).payload == {"n": "after"}


async def test_slow_subscriber_gets_resync_instead_of_unbounded_memory(db, tenant, event_hub):
    async with subscription(tenant, ["tenant"], max_queue=5) as slow, subscription(tenant, ["tenant"]) as fast:
        for i in range(12):
            await publish(tenant, "tenant", {"i": i})
        assert [(await _next(fast)).payload["i"] for _ in range(12)] == list(range(12))

        drained = [(await _next(slow)).payload["i"] for _ in range(5)]
        assert drained == [0, 1, 2, 3, 4]  # the rest was dropped
        marker = await _next(slow)
        assert marker.control and marker.payload == {"reason": "overflow"}
        await publish(tenant, "tenant", {"i": "next"})
        assert (await _next(slow)).payload == {"i": "next"}


async def test_closed_hub_ends_subscriptions(db, tenant):
    hub = events.EventHub()
    await hub.start()
    sub = hub.subscribe(tenant, ["tenant"])
    await hub.stop()
    with pytest.raises(SubscriptionClosed):
        await sub.get(timeout=1)
    assert [e async for e in sub] == []


# --- SSE ------------------------------------------------------------------------------------


class _Log:
    """A stored, sequence-numbered stream (stands in for messages or handoff_events)."""

    def __init__(self, tenant, topic: str) -> None:
        self.tenant, self.topic, self.rows, self.replays = tenant, topic, [], []

    async def append(self, body: str, *, notify: bool = True) -> int:
        seq = len(self.rows) + 1
        self.rows.append({"seq": seq, "body": body})
        if notify:
            await publish(self.tenant, self.topic, {"seq": seq, "body": body}, event="message", seq=seq)
        return seq

    async def replay(self, after: int) -> list[dict]:
        self.replays.append(after)
        return [{"event": "message", "payload": row, "seq": row["seq"]} for row in self.rows if row["seq"] > after]


async def _collect(stream, count: int, timeout: float = 5.0) -> list[dict]:
    frames = []
    async with asyncio.timeout(timeout):
        async for frame in stream:
            frames.append(_decode(frame))
            if len(frames) == count:
                break
    return frames


async def test_sse_frames_carry_event_id_and_json(db, tenant, event_hub):
    stream = sse_events(tenant, ["thread:t1"])
    try:
        ready = _decode(await stream.__anext__())
        assert ready == {"event": "ready", "data": {}, "retry": "3000"}
        await publish(tenant, "thread:t1", {"body": "line one\nline two"}, event="message", seq=4)
        await publish(tenant, "thread:t1", {"typing": True}, event="typing")
        first, second = await _collect(stream, 2)
        assert first == {"id": "4", "event": "message", "data": {"body": "line one\nline two"}}
        assert second == {"event": "typing", "data": {"typing": True}}  # no seq, no id
    finally:
        await stream.aclose()
    assert not event_hub._subscriptions


async def test_sse_resume_replays_missed_events_then_continues_live(db, tenant, event_hub):
    log = _Log(tenant, "thread:t2")
    for body in ("one", "two", "three", "four"):
        await log.append(body, notify=False)  # stored while the browser was disconnected

    stream = sse_events(tenant, ["thread:t2"], after=2, replay=log.replay)  # Last-Event-ID: 2
    try:
        assert _decode(await stream.__anext__())["event"] == "ready"
        replayed = await _collect(stream, 2)
        assert [(f["id"], f["data"]["body"]) for f in replayed] == [("3", "three"), ("4", "four")]
        await log.append("five")
        live = await _collect(stream, 1)
        assert (live[0]["id"], live[0]["data"]["body"]) == ("5", "five")
        assert log.replays == [2]
    finally:
        await stream.aclose()


async def test_sse_drops_duplicates_and_fills_gaps(db, tenant, event_hub):
    log = _Log(tenant, "thread:t3")
    await log.append("one", notify=False)
    stream = sse_events(tenant, ["thread:t3"], after=0, replay=log.replay)
    try:
        assert _decode(await stream.__anext__())["event"] == "ready"
        assert (await _collect(stream, 1))[0]["id"] == "1"

        # A notification for something already replayed arrives late: dropped.
        await publish(tenant, "thread:t3", {"seq": 1, "body": "one"}, event="message", seq=1)
        # Two rows are stored but only the second notification gets through: the gap is refilled.
        await log.append("two", notify=False)
        await log.append("three")
        frames = await _collect(stream, 2)
        assert [(f["id"], f["data"]["body"]) for f in frames] == [("2", "two"), ("3", "three")]
        assert log.replays == [0, 1]
    finally:
        await stream.aclose()


async def test_sse_resync_backfills_and_is_forwarded(db, tenant, event_hub):
    log = _Log(tenant, "handoff:h9")
    await log.append("one", notify=False)
    stream = sse_events(tenant, ["handoff:h9"], after=1, replay=log.replay)
    try:
        assert _decode(await stream.__anext__())["event"] == "ready"
        await asyncio.sleep(0.05)
        await log.append("two", notify=False)  # written while the listener was down
        for sub in list(event_hub._subscriptions):
            sub._signal_resync("listener_reconnected")
        frames = await _collect(stream, 2)
        assert (frames[0]["id"], frames[0]["data"]["body"]) == ("2", "two")
        assert frames[1] == {"event": "resync", "data": {"reason": "listener_reconnected"}}
    finally:
        await stream.aclose()


async def test_sse_without_cursor_starts_live_and_noncontiguous_streams_skip_gap_replay(db, tenant, event_hub):
    log = _Log(tenant, "tenant")
    await log.append("old", notify=False)
    stream = sse_events(tenant, ["tenant"], replay=log.replay, contiguous=False)
    try:
        assert _decode(await stream.__anext__())["event"] == "ready"
        await publish(tenant, "tenant", {"n": 1}, event="activity", seq=10)
        await publish(tenant, "tenant", {"n": 2}, event="activity", seq=25)  # holes are normal here
        frames = await _collect(stream, 2)
        assert [f["id"] for f in frames] == ["10", "25"]
        assert log.replays == []
    finally:
        await stream.aclose()


def test_parse_last_event_id():
    def request(value: str | None):
        headers = [(b"last-event-id", value.encode())] if value is not None else []
        return Request({"type": "http", "headers": headers, "method": "GET", "path": "/"})

    assert events.parse_last_event_id(request("42")) == 42
    assert events.parse_last_event_id(request(" 7 ")) == 7
    assert events.parse_last_event_id(request("abc")) is None
    assert events.parse_last_event_id(request("-1")) is None
    assert events.parse_last_event_id(request(None)) is None


class _QuietServer(uvicorn.Server):
    def install_signal_handlers(self) -> None:  # pragma: no cover - older uvicorn
        pass

    def capture_signals(self):  # keep pytest's own Ctrl+C handling
        from contextlib import nullcontext

        return nullcontext()


async def test_sse_over_real_http_with_keepalive_and_last_event_id(app, tenant, principal):
    """The whole path: uvicorn, EventSourceResponse, Last-Event-ID replay, live event, keep-alive."""
    from demarly.activity import log_activity

    log = _Log(tenant, "thread:http")
    for body in ("one", "two", "three"):
        await log.append(body, notify=False)

    @app.get("/test/stream")
    async def stream(request: Request):
        return events.sse_response(request, tenant, ["thread:http"], replay=log.replay, keepalive=0.2)

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = _QuietServer(uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="off", log_level="warning"))
    task = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(10):
            while not server.started:
                await asyncio.sleep(0.02)
        lines: list[str] = []
        async with httpx.AsyncClient(timeout=10) as http:
            async with http.stream(
                "GET", f"http://127.0.0.1:{port}/test/stream", headers={"Last-Event-ID": "1"}
            ) as response:
                assert response.status_code == 200
                assert response.headers["content-type"].startswith("text/event-stream")
                assert response.headers["cache-control"] == "no-cache, no-transform"
                assert response.headers["x-accel-buffering"] == "no"
                assert response.headers["x-request-id"].startswith("req_")
                published = False
                async with asyncio.timeout(10):
                    async for line in response.aiter_lines():
                        lines.append(line)
                        if not published and "id: 3" in lines:
                            published = True
                            await log.append("four")
                        if "id: 4" in lines and ": keep-alive" in lines:
                            break

            # The tenant stream replays activity by seq from ?after=.
            first = await log_activity(tenant, actor_type="system", action="test.one")
            await log_activity(tenant, actor_type="system", action="test.two")
            tenant_lines: list[str] = []
            async with http.stream("GET", f"http://127.0.0.1:{port}/api/events?after={first['seq']}") as response:
                assert response.status_code == 200
                async with asyncio.timeout(10):
                    async for line in response.aiter_lines():
                        tenant_lines.append(line)
                        if line.startswith("data: ") and "test.two" in line:
                            break
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 15)

    text = "\n".join(lines)
    assert "event: ready" in lines
    assert "id: 1" not in lines  # already seen by the client
    assert lines.index("id: 2") < lines.index("id: 3") < lines.index("id: 4")
    assert '"body":"four"' in text and ": keep-alive" in lines
    assert "event: activity" in tenant_lines
    assert not any("test.one" in line for line in tenant_lines)
    async with asyncio.timeout(5):  # both streams released their subscriptions when the client left
        while events.get_hub()._subscriptions:
            await asyncio.sleep(0.02)
