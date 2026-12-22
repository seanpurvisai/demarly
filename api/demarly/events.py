"""Events: publish anywhere, receive in every API process, stream to the browser.

    await publish(tenant_id, "thread:<id>", {"message": row}, event="message", seq=row["seq"])

    async for ev in subscribe(tenant_id, ["tenant"]):          # ev.topic, ev.event, ev.payload, ev.seq
        ...

    return sse_response(request, tenant_id, [f"thread:{thread_id}"], replay=load_after)

How it works

* `publish` sends a Postgres `NOTIFY` through the normal query helpers, so inside `db.transaction()`
  the event is delivered when the transaction commits and dropped when it rolls back.
* Each API process holds one dedicated `LISTEN` connection (`EventHub`). It reconnects on failure and
  fans events out in-process to subscribers, filtered by tenant and topic.
* A payload too large for NOTIFY (8000 bytes) is parked in `event_outbox` and the notification
  carries a pointer; the hub reads it back before delivery.
* Delivery is at-most-once. When events may have been missed (listener reconnect, slow subscriber)
  subscribers get a control event named `resync`. Streams with a sequence number recover exactly
  through `replay`; anything else should refetch its state.

Topics: `tenant` (agent status, approvals, activity), `thread:<id>`, `handoff:<id>`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets as _stdlib_secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import asyncpg
from fastapi import Request
from pydantic_core import to_jsonable_python
from sse_starlette import EventSourceResponse, ServerSentEvent

from demarly import db
from demarly.config import get_settings
from demarly.jobs import recurring

logger = logging.getLogger("demarly.events")

CHANNEL = "demarly_events"
# NOTIFY refuses payloads of 8000 bytes or more; leave room for the envelope.
MAX_INLINE_BYTES = 7000
RESYNC = "resync"
TOPIC_TENANT = "tenant"

ChannelCallback = Callable[[str], None]
Replay = Callable[[int], Awaitable[Iterable["Event | dict[str, Any]"]]]


@dataclass(frozen=True)
class Event:
    tenant_id: UUID
    topic: str
    event: str  # the SSE event name: "message", "activity", "agent.status", ...
    payload: dict[str, Any] = field(default_factory=dict)
    seq: int | None = None  # set on sequence-numbered streams; becomes the SSE id
    control: bool = False  # True for hub-generated events such as `resync`


class SubscriptionClosed(Exception):
    """The hub stopped; no more events will arrive on this subscription."""


def thread_topic(thread_id: UUID | str) -> str:
    return f"thread:{thread_id}"


def handoff_topic(handoff_id: UUID | str) -> str:
    return f"handoff:{handoff_id}"


# --------------------------------------------------------------------------------------------
# Publish
# --------------------------------------------------------------------------------------------


async def publish(
    tenant_id: UUID,
    topic: str,
    payload: dict[str, Any] | None = None,
    *,
    event: str = "message",
    seq: int | None = None,
) -> None:
    """Send an event to every subscriber of `topic` in this tenant, in every API process."""
    message = await _notification(tenant_id, topic, event, payload or {}, seq)
    await db.execute("SELECT pg_notify($1, $2)", CHANNEL, message)


async def publish_rows(tenant_id: UUID, topic: str, rows: Sequence[dict[str, Any]], *, event: str) -> None:
    """Emit one event per sequenced row, in order, in one database round trip for inline payloads."""
    messages = [await _notification(tenant_id, topic, event, row, row["seq"]) for row in rows]
    await db.execute(
        "SELECT pg_notify($1, msg) FROM unnest($2::text[]) WITH ORDINALITY AS m(msg, ord) ORDER BY ord",
        CHANNEL,
        messages,
    )


async def _notification(tenant_id: UUID, topic: str, event: str, payload: dict[str, Any], seq: int | None) -> str:
    body = to_jsonable_python(payload, fallback=str)
    envelope: dict[str, Any] = {
        "t": str(tenant_id),
        "k": topic,
        "e": event,
        # Postgres folds identical notifications inside one transaction; the nonce keeps them apart.
        "n": _stdlib_secrets.token_hex(4),
    }
    if seq is not None:
        envelope["s"] = int(seq)
    inline = json.dumps({**envelope, "p": body}, ensure_ascii=False, separators=(",", ":"))
    if len(inline.encode("utf-8")) <= MAX_INLINE_BYTES:
        return inline
    outbox_id = await db.fetchval(
        "INSERT INTO event_outbox (tenant_id, topic, payload) VALUES ($1, $2, $3) RETURNING id",
        tenant_id,
        topic,
        body,
    )
    return json.dumps({**envelope, "ref": str(outbox_id)}, separators=(",", ":"))


@recurring("events.sweep_outbox", every=300)
async def sweep_outbox() -> None:
    """Parked payloads are read within moments of the notification; an hour is generous."""
    await db.execute("DELETE FROM event_outbox WHERE created_at < now() - interval '1 hour'")


# --------------------------------------------------------------------------------------------
# Subscriptions
# --------------------------------------------------------------------------------------------


class Subscription:
    """A filtered, bounded queue of events. Iterate it, or call `get()`."""

    def __init__(self, hub: EventHub, tenant_id: UUID, topics: Iterable[str], *, max_queue: int = 1000) -> None:
        self._hub = hub
        self.tenant_id = UUID(str(tenant_id))
        self.topics = frozenset(topics)
        self._queue: asyncio.Queue[Event | None] = asyncio.Queue(maxsize=max_queue)
        self._overflowed = False
        self._closed = False

    def _offer(self, event: Event) -> None:
        if self._closed:
            return
        if self._overflowed:
            # Stay silent until the reader drains the queue, then tell it that it missed events.
            if self._queue.empty():
                self._overflowed = False
                self._queue.put_nowait(self._resync("overflow"))
                self._put(event)
            return
        self._put(event)

    def _put(self, event: Event) -> None:
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            self._overflowed = True
            logger.warning("event subscriber too slow; dropping events until it catches up")

    def _resync(self, reason: str) -> Event:
        return Event(self.tenant_id, "", RESYNC, {"reason": reason}, control=True)

    def _signal_resync(self, reason: str) -> None:
        if not self._closed and not self._overflowed:
            self._put(self._resync(reason))

    def _end(self) -> None:
        self._closed = True
        while True:
            try:
                self._queue.put_nowait(None)
                return
            except asyncio.QueueFull:
                self._queue.get_nowait()

    async def get(self, timeout: float | None = None) -> Event:
        """Next event. Raises `TimeoutError` after `timeout` seconds, `SubscriptionClosed` at shutdown."""
        if self._overflowed and self._queue.empty():
            self._overflowed = False
            return self._resync("overflow")
        if timeout is None:
            item = await self._queue.get()
        else:
            async with asyncio.timeout(timeout):
                item = await self._queue.get()
        if item is None:
            self._queue.put_nowait(None)  # keep the sentinel for any later call
            raise SubscriptionClosed()
        return item

    def close(self) -> None:
        self._closed = True
        self._hub._subscriptions.discard(self)

    def __aiter__(self) -> AsyncIterator[Event]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[Event]:
        while True:
            try:
                yield await self.get()
            except SubscriptionClosed:
                return


class EventHub:
    """One LISTEN connection per process, with reconnect, plus in-process fan-out."""

    def __init__(self, dsn: str | None = None, *, probe_interval: float = 20.0, reconnect_delay: float = 0.5) -> None:
        self._dsn = dsn or get_settings().database_url
        self._probe_interval = probe_interval
        self._reconnect_delay = reconnect_delay
        self._subscriptions: set[Subscription] = set()
        self._channel_callbacks: dict[str, list[ChannelCallback]] = {}
        self._inbox: asyncio.Queue[str] = asyncio.Queue()
        self._connected = asyncio.Event()
        self._listen_task: asyncio.Task[None] | None = None
        self._dispatch_task: asyncio.Task[None] | None = None
        self._conn: asyncpg.Connection | None = None
        self._conn_lock = asyncio.Lock()  # one statement at a time on the LISTEN connection
        self._stopping = False
        self.reconnects = 0

    # -- lifecycle --

    async def start(self, *, timeout: float = 15.0) -> None:
        if self._listen_task is not None:
            return
        self._stopping = False
        self._dispatch_task = asyncio.create_task(self._dispatch_loop(), name="demarly-events-dispatch")
        self._listen_task = asyncio.create_task(self._listen_loop(), name="demarly-events-listen")
        try:
            await self.wait_connected(timeout)
        except TimeoutError:
            logger.warning("event listener not connected after %.0fs; still retrying in the background", timeout)

    async def stop(self) -> None:
        self._stopping = True
        for task in (self._listen_task, self._dispatch_task):
            if task is not None:
                task.cancel()
        for task in (self._listen_task, self._dispatch_task):
            if task is not None:
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
        self._listen_task = self._dispatch_task = None
        self._connected.clear()
        for sub in list(self._subscriptions):
            sub._end()
        self._subscriptions.clear()

    async def wait_connected(self, timeout: float | None = None) -> None:
        async with asyncio.timeout(timeout):
            await self._connected.wait()

    @property
    def connected(self) -> bool:
        return self._connected.is_set()

    @property
    def listener_pid(self) -> int | None:
        """Backend pid of the LISTEN connection (tests use it to simulate a dropped connection)."""
        return self._conn.get_server_pid() if self._conn is not None and not self._conn.is_closed() else None

    # -- subscriptions --

    def subscribe(self, tenant_id: UUID, topics: Iterable[str], *, max_queue: int = 1000) -> Subscription:
        sub = Subscription(self, tenant_id, topics, max_queue=max_queue)
        self._subscriptions.add(sub)
        return sub

    async def on_channel(self, channel: str, callback: ChannelCallback) -> Callable[[], None]:
        """Also LISTEN on another channel and call `callback(payload)` for each notification
        (the job worker uses this for wake-ups). Returns a function that removes the callback."""
        callbacks = self._channel_callbacks.setdefault(channel, [])
        first = not callbacks
        callbacks.append(callback)
        conn = self._conn
        if first and conn is not None and not conn.is_closed():
            try:
                async with self._conn_lock:
                    await conn.add_listener(channel, self._on_notify)
            except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError):
                pass  # the connection is going away; the reconnect listens on every known channel

        def remove() -> None:
            if callback in callbacks:
                callbacks.remove(callback)

        return remove

    # -- internals --

    def _on_notify(self, _conn: Any, _pid: int, channel: str, payload: str) -> None:
        if channel == CHANNEL:
            self._inbox.put_nowait(payload)
            return
        for callback in list(self._channel_callbacks.get(channel, ())):
            try:
                callback(payload)
            except Exception:
                logger.exception("channel callback failed for %s", channel)

    async def _listen_loop(self) -> None:
        first = True
        while not self._stopping:
            conn: asyncpg.Connection | None = None
            try:
                conn = await asyncpg.connect(self._dsn, timeout=10)
                async with self._conn_lock:
                    await conn.add_listener(CHANNEL, self._on_notify)
                    for channel in list(self._channel_callbacks):
                        await conn.add_listener(channel, self._on_notify)
                    self._conn = conn
                self._connected.set()
                if not first:
                    self.reconnects += 1
                    logger.info("event listener reconnected")
                    for sub in list(self._subscriptions):
                        sub._signal_resync("listener_reconnected")
                first = False
                closed = asyncio.Event()
                conn.add_termination_listener(lambda _c, closed=closed: closed.set())
                while not closed.is_set():
                    try:
                        async with asyncio.timeout(self._probe_interval):
                            await closed.wait()
                    except TimeoutError:
                        async with self._conn_lock:
                            await conn.execute("SELECT 1", timeout=10)  # notices a half-open connection
            except asyncio.CancelledError:
                raise
            except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError, TimeoutError) as exc:
                logger.warning("event listener connection lost: %s", exc)
            finally:
                self._connected.clear()
                self._conn = None
                if conn is not None and not conn.is_closed():
                    try:
                        await asyncio.shield(conn.close(timeout=2))
                    except (Exception, asyncio.CancelledError):
                        conn.terminate()
            if not self._stopping:
                await asyncio.sleep(self._reconnect_delay)

    async def _dispatch_loop(self) -> None:
        while True:
            raw = await self._inbox.get()
            try:
                event = await self._decode(raw)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("could not decode event notification")
                continue
            if event is None:
                continue
            for sub in list(self._subscriptions):
                if sub.tenant_id == event.tenant_id and event.topic in sub.topics:
                    sub._offer(event)

    async def _decode(self, raw: str) -> Event | None:
        data = json.loads(raw)
        tenant_id = UUID(data["t"])
        topic = data["k"]
        if not any(s.tenant_id == tenant_id and topic in s.topics for s in self._subscriptions):
            return None  # nobody here is listening; skip the outbox read too
        if "ref" in data:
            payload = await db.fetchval(
                "SELECT payload FROM event_outbox WHERE id = $1 AND tenant_id = $2", UUID(data["ref"]), tenant_id
            )
            if payload is None:
                logger.warning("event outbox row %s is gone; dropping the event", data["ref"])
                return None
        else:
            payload = data.get("p") or {}
        return Event(tenant_id, topic, data.get("e", "message"), payload, data.get("s"))


_hub: EventHub | None = None


async def start_events(dsn: str | None = None) -> EventHub:
    """Start this process's hub (called from the app lifespan)."""
    global _hub
    if _hub is None:
        _hub = EventHub(dsn)
    await _hub.start()
    return _hub


async def stop_events() -> None:
    global _hub
    hub, _hub = _hub, None
    if hub is not None:
        await hub.stop()


def get_hub() -> EventHub:
    if _hub is None:
        raise RuntimeError("The event hub is not running. It starts with the app (see demarly.main lifespan).")
    return _hub


def hub_running() -> bool:
    return _hub is not None


@asynccontextmanager
async def subscription(tenant_id: UUID, topics: Iterable[str], *, max_queue: int = 1000) -> AsyncIterator[Subscription]:
    """Subscribe for the duration of the block. Events published after entry are not missed."""
    sub = get_hub().subscribe(tenant_id, topics, max_queue=max_queue)
    try:
        yield sub
    finally:
        sub.close()


async def subscribe(tenant_id: UUID, topics: Iterable[str]) -> AsyncIterator[Event]:
    """Yield events for the topics until the hub stops.

    The subscription begins when iteration begins and ends when the generator is closed. For
    exact control use `subscription()`: it subscribes on entry, so nothing published after that
    point is missed, and unsubscribes on exit. If you leave an `async for` over `subscribe()`
    early, wrap it in `contextlib.aclosing(...)` so the subscription is released at once rather
    than when the generator is garbage collected.
    """
    async with subscription(tenant_id, topics) as sub:
        async for event in sub:
            yield event


# --------------------------------------------------------------------------------------------
# Server-sent events
# --------------------------------------------------------------------------------------------


def parse_last_event_id(request: Request) -> int | None:
    """The `Last-Event-ID` header the browser sends on reconnect, when it is a sequence number."""
    raw = request.headers.get("last-event-id", "").strip()
    return int(raw) if raw.isdigit() else None


def _as_event(item: Event | dict[str, Any], tenant_id: UUID, default_topic: str) -> Event:
    if isinstance(item, Event):
        return item
    return Event(
        tenant_id,
        item.get("topic", default_topic),
        item.get("event", "message"),
        item.get("payload", {}),
        item.get("seq"),
    )


def _frame(event: Event) -> ServerSentEvent:
    data = json.dumps(to_jsonable_python(event.payload, fallback=str), ensure_ascii=False, separators=(",", ":"))
    return ServerSentEvent(data=data, event=event.event, id=str(event.seq) if event.seq is not None else None)


async def sse_events(
    tenant_id: UUID,
    topics: Sequence[str],
    *,
    after: int | None = None,
    replay: Replay | None = None,
    contiguous: bool = True,
) -> AsyncIterator[ServerSentEvent]:
    """The event stream behind `sse_response`, as frames. Exposed so it can be tested without HTTP.

    `replay(after_seq)` returns the stored events with `seq > after_seq`, oldest first, as `Event`s
    or dicts with `event`, `payload`, `seq` (and optionally `topic`). With it the stream is exact:
    it backfills from `after`, drops duplicates, and refills any gap it sees in the live sequence
    or after a `resync`. Use one sequence space per stream (one thread, one handoff, or the
    tenant's activity feed).

    `contiguous=True` (the default) means the sequence has no holes (1, 2, 3, ...), as with
    `messages.seq` and `handoff_events.seq`, so a jump triggers a replay. Pass False for sequences
    with natural holes such as `activity_log.seq`; those are replayed on resume and resync only.
    """
    topics = list(topics)
    default_topic = topics[0] if topics else ""
    last = after

    async def backfill() -> AsyncIterator[ServerSentEvent]:
        nonlocal last
        if replay is None or last is None:
            return
        for item in await replay(last):
            stored = _as_event(item, tenant_id, default_topic)
            if stored.seq is not None and stored.seq > last:
                last = stored.seq
                yield _frame(stored)

    async with subscription(tenant_id, topics) as sub:
        # Subscribed first, then backfilled: anything committed in between arrives twice and the
        # sequence check below drops the second copy.
        yield ServerSentEvent(data="{}", event="ready", retry=3000)
        async for frame in backfill():
            yield frame
        async for event in sub:
            if event.control:
                async for frame in backfill():
                    yield frame
                yield _frame(event)
                continue
            if event.seq is None:
                yield _frame(event)
                continue
            if last is not None and event.seq <= last:
                continue
            if contiguous and replay is not None and last is not None and event.seq > last + 1:
                async for frame in backfill():  # a notification was missed or arrived out of order
                    yield frame
                if event.seq <= last:
                    continue
            last = event.seq
            yield _frame(event)


def sse_response(
    request: Request,
    tenant_id: UUID,
    topics: Sequence[str],
    *,
    replay: Replay | None = None,
    after: int | None = None,
    contiguous: bool = True,
    keepalive: float = 15.0,
) -> EventSourceResponse:
    """A keep-alive SSE response for the topics.

    Resume: the cursor is `after` when given (use a query parameter for the first connection, with
    the last sequence number the client already holds), otherwise the `Last-Event-ID` header the
    browser sends when it reconnects. A comment line goes out every `keepalive` seconds.
    """
    cursor = after if after is not None else parse_last_event_id(request)
    return EventSourceResponse(
        sse_events(tenant_id, topics, after=cursor, replay=replay, contiguous=contiguous),
        ping=keepalive,
        ping_message_factory=lambda: ServerSentEvent(comment="keep-alive"),
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
