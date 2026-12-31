"""A small in-process runs API for the runs_http adapter tests.

Markers in the submitted `input` choose the script:

* `[slow]` waits until stop, instead of finishing on its own
* `[fail]` ends failed
* `[ask]` waits on `POST /clarify`
* `[approve]` waits on `POST /approval`
* `[drop]` closes the event stream after one event and refuses further streams
"""

from __future__ import annotations

import asyncio
import json
import socket
import time
from contextlib import nullcontext
from dataclasses import dataclass, field
from secrets import compare_digest
from typing import Any
from uuid import uuid4

import uvicorn
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

TERMINAL = {"completed", "failed", "cancelled", "unknown"}
HAPPY_TEXT = "Answer ready. " * 3  # 42 one-character deltas, coalesced by the adapter


class _Stopped(Exception):
    pass


class _QuietServer(uvicorn.Server):
    def install_signal_handlers(self) -> None:  # pragma: no cover - older uvicorn
        return None

    def capture_signals(self):
        return nullcontext()


@dataclass
class Run:
    session_id: str | None
    task: str
    drop_sse: bool = False
    id: str = field(default_factory=lambda: f"run_{uuid4().hex}")
    status: str = "running"
    final: dict[str, Any] = field(default_factory=dict)
    pending: dict[str, Any] | None = None
    reply: str | bool | None = None
    events: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    stop_requested: asyncio.Event = field(default_factory=asyncio.Event)
    reply_ready: asyncio.Event = field(default_factory=asyncio.Event)
    sse_opens: int = 0
    deltas: int = 0
    legacy: bool = False

    def emit(self, event: str, **data: object) -> None:
        self.events.append((event, {"event": event, "run_id": self.id, "timestamp": time.time(), **data}))
        self.changed.set()

    def snapshot(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "object": "hermes.run", "run_id": self.id, "status": self.status, "session_id": self.session_id or self.id,
            "model": "hermes-agent",
        }
        if self.pending is not None:
            if self.legacy:
                data["approval"] = self.pending
            else:
                data["pending_controls"] = [self.pending]
        return {**data, **self.final}

    def finish(self, status: str, **data: object) -> None:
        self.pending = None
        self.status = status
        self.final = dict(data)
        self.emit(f"run.{status}", **data)

    async def pause(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self.stop_requested.wait(), timeout=seconds)
        except TimeoutError:
            if not self.stop_requested.is_set():
                return
        raise _Stopped

    async def ask(self, kind: str, **data: str) -> str | bool:
        self.reply = None
        self.reply_ready.clear()
        prompt_id = f"req_{uuid4().hex}"
        if kind == "approval":
            self.status = "waiting_for_approval"
        identity = {"request_id": prompt_id} if self.legacy else {"prompt_id": prompt_id, "execution_generation": 7}
        self.pending = {"kind": kind, **identity, **data}
        self.emit(f"{kind}.request", **self.pending)
        reply_task = asyncio.create_task(self.reply_ready.wait())
        stop_task = asyncio.create_task(self.stop_requested.wait())
        try:
            await asyncio.wait({reply_task, stop_task}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (reply_task, stop_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(reply_task, stop_task, return_exceptions=True)
        if self.reply is None:
            raise _Stopped
        return self.reply

    def respond(self, kind: str, body: dict[str, Any]) -> dict[str, Any]:
        if self.pending is None or self.pending["kind"] != kind:
            raise HTTPException(409, f"No pending {kind} request")
        field = "answer" if kind == "clarify" else "choice"
        expected = {"request_id", field} if self.legacy else {"request_id", "execution_generation", field}
        if set(body) != expected or not isinstance(body[field], str):
            raise HTTPException(400, "Invalid control body")
        if body["request_id"] != (self.pending.get("prompt_id") or self.pending.get("request_id")):
            raise HTTPException(409, "Request ID does not match the pending request")
        if body.get("execution_generation") != self.pending.get("execution_generation"):
            raise HTTPException(409, "Stale execution generation")
        if kind == "approval" and body[field] not in {"once", "deny"}:
            raise HTTPException(400, "Invalid approval choice")
        resolved = body["request_id"]
        self.pending = None
        self.status = "running"
        self.reply = body[field] if kind == "clarify" else body[field] == "once"
        self.reply_ready.set()
        if self.legacy:
            self.emit("approval.responded", request_id=resolved, choice=body[field], resolved=1)
            return {"run_id": self.id, "request_id": resolved, "choice": body[field], "resolved": 1}
        self.emit(f"{kind}.settled", prompt_id=resolved, execution_generation=body["execution_generation"])
        return {"run_id": self.id, "status": "resolved", "prompt_id": resolved}


def create_app(gate: Gateway) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)

    def authorize(authorization: str | None) -> None:
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not token or not compare_digest(token.encode(), gate.key.encode()):
            raise HTTPException(401, "The API key was rejected.", headers={"WWW-Authenticate": "Bearer"})

    def get_run(run_id: str) -> Run:
        run = gate.runs.get(run_id)
        if run is None:
            raise HTTPException(404, "Run not found")
        return run

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "platform": "hermes-agent", "version": "fake"}

    @app.get("/v1/capabilities")
    async def capabilities(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        authorize(authorization)
        advertised = {
            "run_submission": True,
            "run_status": True,
            "run_events_sse": True,
            "run_stop": True,
        }
        for name in gate.hide:
            advertised.pop(name, None)
        return {"object": "hermes.api_server.capabilities", "features": advertised}

    @app.post("/v1/runs")
    async def submit(request: Request, authorization: str | None = Header(default=None)) -> JSONResponse:
        authorize(authorization)
        body = await request.json()
        if not isinstance(body, dict) or not isinstance(body.get("input"), str):
            raise HTTPException(400, "input is required")
        if gate.refusal:
            return JSONResponse({"error": {"code": gate.refusal, "message": "Session belongs to another surface"}}, 409)
        fingerprint = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
        idempotency = request.headers.get("idempotency-key")
        if idempotency and idempotency in gate.idempotency:
            original, run = gate.idempotency[idempotency]
            if original != fingerprint:
                return JSONResponse({"error": {"code": "idempotency_key_conflict"}}, 409)
            return JSONResponse({"run_id": run.id, "status": run.status, "replayed": True}, 202,
                                headers={"Idempotency-Replayed": "true"})
        run = Run(session_id=body.get("session_id"), task=body["input"], drop_sse="[drop]" in body["input"],
                  legacy=gate.legacy)
        gate.runs[run.id] = run
        gate.creates.append(body)
        task = asyncio.create_task(_execute(run))
        gate.tasks.add(task)
        task.add_done_callback(gate.tasks.discard)
        if idempotency:
            gate.idempotency[idempotency] = (fingerprint, run)
        return JSONResponse({"run_id": run.id, "status": "started", "replayed": False}, 202)

    @app.get("/v1/runs/{run_id}")
    async def status(run_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        authorize(authorization)
        gate.status_reads += 1
        if gate.status_delay:
            await asyncio.sleep(gate.status_delay)
        snapshot = get_run(run_id).snapshot()
        if gate.omit_status_errors:
            snapshot.pop("error", None)
        return snapshot

    @app.get("/v1/runs/{run_id}/events")
    async def events(
        run_id: str,
        authorization: str | None = Header(default=None),
        last_event_id: int = Header(default=-1, alias="Last-Event-ID"),
    ) -> StreamingResponse:
        authorize(authorization)
        run = get_run(run_id)
        run.sse_opens += 1
        gate.sse_opens += 1
        if run.drop_sse and run.sse_opens > 1:
            raise HTTPException(503, "The event stream is unavailable.")
        if gate.events_delay:
            await asyncio.sleep(gate.events_delay)

        async def stream() -> Any:
            yield ": open\n\n"
            cursor = max(0, last_event_id + 1)
            while True:
                while cursor < len(run.events):
                    event, data = run.events[cursor]
                    if event == "message.delta":
                        run.deltas += 1
                    yield f"id: {cursor}\ndata: {json.dumps({**data, 'seq': cursor})}\n\n"
                    cursor += 1
                    if run.drop_sse:
                        return
                if run.status in TERMINAL or run.drop_sse:
                    return
                waiter = asyncio.create_task(run.changed.wait())
                try:
                    await asyncio.wait_for(asyncio.shield(waiter), timeout=1.0)
                except TimeoutError:
                    yield ": keepalive\n\n"
                finally:
                    if not waiter.done():
                        waiter.cancel()
                run.changed.clear()

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @app.post("/v1/runs/{run_id}/stop")
    async def stop(run_id: str, authorization: str | None = Header(default=None)) -> Any:
        authorize(authorization)
        run = get_run(run_id)
        gate.stops.append(run_id)
        if gate.stop_refusal:
            return JSONResponse({"error": {"code": gate.stop_refusal, "message": "Execution outcome is unknown"}}, 409)
        if run.status in TERMINAL:
            return run.snapshot()
        if run.status in {"running", "waiting_for_approval"}:
            run.status = "stopping"
            run.pending = None
            run.stop_requested.set()
            run.reply_ready.set()
            run.changed.set()
        return {"run_id": run.id, "status": run.status}

    @app.post("/v1/runs/{run_id}/clarify")
    async def clarify(
        run_id: str, request: Request, authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        authorize(authorization)
        body = await request.json()
        gate.clarifies.append(body)
        return get_run(run_id).respond("clarify", body)

    @app.post("/v1/runs/{run_id}/approval")
    async def approval(
        run_id: str, request: Request, authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        authorize(authorization)
        body = await request.json()
        gate.approvals.append(body)
        return get_run(run_id).respond("approval", body)

    return app


async def _execute(run: Run) -> None:
    try:
        if "[drop]" in run.task:
            run.emit("message.delta", delta="partial")
            await run.pause(0.35)
            run.finish(
                "completed",
                output="recovered by polling",
                usage={"input_tokens": 4, "output_tokens": 3},
                runtime={"model": "fake-1", "provider": "fake"},
            )
            return
        if "[slow]" in run.task:
            await run.pause(30)
            run.finish(
                "completed", output="slow finished", usage={"input_tokens": 1, "output_tokens": 1}, cost_usd=0.01
            )
            return
        if "[unknown]" in run.task:
            run.status = "unknown"
            run.changed.set()
            return
        await run.pause(0.02)
        run.emit("tool.started", tool="fake_lookup", preview="local facts", tool_call_id="tool_1")
        await run.pause(0.02)

        clarification = ""
        if "[ask]" in run.task:
            clarification = str(await run.ask("clarify", question="What detail should I include?"))
        if "[approve]" in run.task:
            approved = await run.ask("approval", description="Run the simulated tool?", command="fake_lookup")
            if not approved:
                run.emit(
                    "tool.completed", tool="fake_lookup", tool_call_id="tool_1",
                    preview="BLOCKED: Approval denied", error=True, duration=0.02,
                )
                run.finish("completed", output="Approval denied")
                return
        run.emit("tool.completed", tool="fake_lookup", tool_call_id="tool_1", preview="Simulated lookup complete",
                 error=False, duration=0.02)

        if "[subagent]" in run.task:
            run.emit("subagent.complete", status="completed", summary="Child only", cost_usd=0.0125)

        if "[fail]" in run.task:
            run.emit("message.delta", delta="partial")
            run.finish("failed", error="Scripted Hermes failure")
            return

        for character in HAPPY_TEXT:
            run.emit("message.delta", delta=character)
        output = HAPPY_TEXT + (f" Clarification: {clarification}." if clarification else "")
        run.finish(
            "completed",
            output=output,
            usage={"input_tokens": 11, "output_tokens": 7, "total_tokens": 18, "cache_read_tokens": 2,
                   "cache_write_tokens": 1},
            runtime={"model": "fake-1", "provider": "fake", "route_source": "global"},
        )
    except _Stopped:
        await asyncio.sleep(0.05)
        run.finish("cancelled")


@dataclass
class Gateway:
    key: str = "test-key"
    base_url: str = ""
    hide: set[str] = field(default_factory=set)
    legacy: bool = False
    refusal: str | None = None
    stop_refusal: str | None = None
    runs: dict[str, Run] = field(default_factory=dict)
    idempotency: dict[str, tuple[str, Run]] = field(default_factory=dict)
    creates: list[dict[str, Any]] = field(default_factory=list)
    stops: list[str] = field(default_factory=list)
    clarifies: list[dict[str, Any]] = field(default_factory=list)
    approvals: list[dict[str, Any]] = field(default_factory=list)
    tasks: set[asyncio.Task[Any]] = field(default_factory=set)
    status_reads: int = 0
    sse_opens: int = 0
    events_delay: float = 0
    status_delay: float = 0
    omit_status_errors: bool = False
    _server: _QuietServer | None = None
    _task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        app = create_app(self)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        server = _QuietServer(
            uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="off", log_level="warning", access_log=False)
        )
        task = asyncio.create_task(server.serve())
        async with asyncio.timeout(15):
            while not server.started:
                if task.done():
                    task.result()
                await asyncio.sleep(0.02)
        self._server = server
        self._task = task
        self.base_url = f"http://127.0.0.1:{port}"

    async def stop(self) -> None:
        for task in list(self.tasks):
            task.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)
        if self._server is not None:
            self._server.should_exit = True
        if self._task is not None:
            await asyncio.wait_for(self._task, 15)
