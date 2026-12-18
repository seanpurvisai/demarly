"""In-memory simulator of the Hermes Runs API with canonical controls."""

import argparse
import asyncio
import json
import os
import time
from collections import Counter, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from secrets import compare_digest
from uuid import uuid4

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

TERMINAL = {"completed", "failed", "cancelled"}
MODEL = "hermes-agent"
RETENTION_SECONDS = 86400


def error(status: int, message: str, code: str | None = None, *, kind: str = "invalid_request_error"):
    details = {"message": message, "type": kind, "code": code}
    if kind != "gateway_auth_error":
        details["param"] = None
    return JSONResponse({"error": details}, status_code=status)


class RunStopped(Exception):
    pass


@dataclass
class Run:
    id: str
    session_id: str
    prior_turns: int
    model: str
    status: str = "queued"
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    execution_generation: int = 1
    admission_id: str = field(default_factory=lambda: uuid4().hex)
    final: dict = field(default_factory=dict)
    pending: dict | None = None
    reply: str | bool | None = None
    events: deque[dict] = field(default_factory=lambda: deque(maxlen=1000))
    next_seq: int = 0
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    stop_requested: asyncio.Event = field(default_factory=asyncio.Event)

    def emit(self, event: str, **data: object) -> None:
        self.events.append({
            "event": event, "run_id": self.id, "timestamp": time.time(), **data, "seq": self.next_seq,
        })
        self.next_seq += 1
        self.updated_at = time.time()
        self.notify()

    def notify(self) -> None:
        self.changed.set()
        self.changed = asyncio.Event()

    def snapshot(self) -> dict:
        return {
            "object": "hermes.run", "run_id": self.id, "status": self.status,
            "session_id": self.session_id, "model": self.model, "created_at": self.created_at,
            "admission_id": self.admission_id, "execution_generation": self.execution_generation,
            "pending_controls": [self.pending] if self.pending else [], "output": "", "usage": {},
            **self.final,
        }

    def finish(self, status: str, **data: object) -> None:
        self.pending = None
        self.status = status
        self.final = data
        self.emit(
            f"run.{status}", completed=status == "completed", partial=False,
            interrupted=status == "cancelled", **data,
        )

    async def pause(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self.stop_requested.wait(), timeout=seconds)
        except TimeoutError:
            if not self.stop_requested.is_set():
                return
        raise RunStopped

    async def ask(self, kind: str, **data: object) -> str | bool:
        self.reply = None
        self.pending = {
            "kind": kind, "prompt_id": f"req_{uuid4().hex}",
            "execution_generation": self.execution_generation, **data,
        }
        if kind == "approval":
            self.status = "waiting_for_approval"
        self.emit(f"{kind}.request", **self.pending)
        while self.reply is None and not self.stop_requested.is_set():
            await self.changed.wait()
        if self.stop_requested.is_set():
            raise RunStopped
        assert self.reply is not None
        return self.reply

    def respond(self, kind: str, body: dict) -> dict | JSONResponse:
        field = "choice" if kind == "approval" else "answer"
        if set(body) != {"request_id", "execution_generation", field}:
            return error(400, "invalid_params", "invalid_params")
        generation = body["execution_generation"]
        if (
            self.status not in {"running", "waiting_for_approval"}
            or type(generation) is not int
            or generation != self.execution_generation
        ):
            return error(409, "stale_generation", "stale_generation")
        pending = self.pending
        if not pending or pending["kind"] != kind or pending["prompt_id"] != body["request_id"]:
            return error(409, "approval_not_pending", "approval_not_pending")
        reply = body[field]
        if not isinstance(reply, str) or (kind == "approval" and reply not in pending["choices"]):
            return error(400, "invalid_params", "invalid_params")
        resolved_id = pending["prompt_id"]
        self.pending = None
        self.status = "running"
        self.reply = reply if kind == "clarify" else reply != "deny"
        self.emit(f"{kind}.settled", prompt_id=resolved_id, execution_generation=generation)
        return {"run_id": self.id, "status": "resolved", "prompt_id": resolved_id}


async def execute(run: Run, task: str, step: float, slow_step: float) -> None:
    try:
        if not run.stop_requested.is_set():
            run.status = "running"
        await run.pause(step)
        output = [
            "Fake Hermes completed: ",
            task.strip()[:240],
            f". Prior turns: {run.prior_turns}.",
        ]
        if "[ask]" in task:
            answer = await run.ask("clarify", question="What detail should I include?", choices=[], multi_select=False)
            output.append(f" Clarification: {answer}.")

        tool = {"tool": "fake_lookup", "tool_call_id": f"tool_{run.id}"}
        run.emit("tool.started", **tool, preview="local facts")
        approved = True
        if "[approve]" in task:
            approved = await run.ask(
                "approval", command="fake_lookup", description="Run the simulated tool?",
                choices=["once", "deny", "session", "always"],
            )
        duration = 5 * slow_step if "[slow]" in task else step
        await run.pause(duration)
        preview = "Simulated lookup complete" if approved else "BLOCKED: Simulated tool approval denied"
        run.emit("tool.completed", **tool, duration=duration, error=not approved, preview=preview)
        if not approved:
            output.append(" Tool approval was denied.")

        if "[fail]" in task:
            run.finish("failed", error="Scripted Hermes failure")
            return

        for delta in output:
            await run.pause(step)
            run.emit("message.delta", delta=delta)
        text = "".join(output)
        input_tokens, output_tokens = max(1, len(task.split())), len(text.split())
        runtime = {"provider": "", "model": "", "route_source": "global"}
        if run.model != MODEL:
            runtime = {
                "provider": "fake", "model": run.model, "route_source": "raw_request",
                "requested": {"provider": "", "model": run.model},
            }
        run.finish(
            "completed", output=text,
            usage={
                "input_tokens": input_tokens, "output_tokens": output_tokens,
                "total_tokens": input_tokens + output_tokens,
            },
            runtime=runtime,
        )
    except RunStopped:
        await asyncio.sleep(step)
        run.finish("cancelled")


async def event_stream(run: Run, after: int, keepalive: float, *, resuming: bool) -> AsyncIterator[str]:
    yield ": open\n\n"
    if run.events and run.events[0]["seq"] > after + 1:
        data = {
            "event": "replay.truncated", "run_id": run.id, "timestamp": time.time(),
            "oldest_retained_seq": run.events[0]["seq"],
        }
        if resuming:
            data["requested_seq"] = after
        yield f"data: {json.dumps(data)}\n\n"
    while True:
        for data in list(run.events):
            if data["seq"] > after:
                after = data["seq"]
                yield f"id: {after}\ndata: {json.dumps(data)}\n\n"
        if after < run.next_seq - 1:
            continue
        if run.status in TERMINAL:
            yield ": stream closed\n\n"
            return
        try:
            await asyncio.wait_for(run.changed.wait(), timeout=keepalive)
        except TimeoutError:
            yield ": keepalive\n\n"


def create_app(
    key: str, *, step: float = 0.1, slow_step: float = 4.0, keepalive: float = 10.0
) -> FastAPI:
    runs: dict[str, Run] = {}
    idempotency: dict[str, tuple[str, Run]] = {}
    sessions: Counter[str] = Counter()
    tasks: set[asyncio.Task] = set()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        active = list(tasks)
        for task in active:
            task.cancel()
        await asyncio.gather(*active, return_exceptions=True)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)

    @app.middleware("http")
    async def authorize(request: Request, call_next):
        if request.url.path not in {"/health", "/v1/health"}:
            scheme, _, token = request.headers.get("Authorization", "").partition(" ")
            if scheme != "Bearer" or not compare_digest(token.strip().encode(), key.encode()):
                return error(
                    401, "Invalid gateway API key (API_SERVER_KEY)", "gateway_auth_failed", kind="gateway_auth_error",
                )
        return await call_next(request)

    @app.get("/health")
    @app.get("/v1/health")
    async def health():
        return {"status": "ok", "platform": "hermes-agent", "version": "fake"}

    @app.get("/v1/capabilities")
    async def capabilities():
        paths = {
            "runs": ("POST", "/v1/runs"),
            "run_status": ("GET", "/v1/runs/{run_id}"),
            "run_events": ("GET", "/v1/runs/{run_id}/events"),
            "run_stop": ("POST", "/v1/runs/{run_id}/stop"),
            "run_approval": ("POST", "/v1/runs/{run_id}/approval"),
        }
        return {
            "object": "hermes.api_server.capabilities", "platform": "hermes-agent", "model": MODEL,
            "auth": {"type": "bearer", "required": True},
            "features": {
                "run_submission": True, "run_status": True, "run_events_sse": True, "run_stop": True,
                "run_approval_response": True, "approval_events": True, "tool_progress_events": True,
                # Released Hermes builds do not advertise this; set FAKE_HERMES_IDEMPOTENCY=1 to opt in.
                **(
                    {"runs_idempotency": {"supported": True, "durable": False, "retention_seconds": RETENTION_SECONDS}}
                    if os.environ.get("FAKE_HERMES_IDEMPOTENCY") == "1"
                    else {}
                ),
            },
            "endpoints": {name: {"method": method, "path": path} for name, (method, path) in paths.items()},
        }

    @app.post("/v1/runs")
    async def submit(request: Request):
        body = await read_body(request)
        if body is None:
            return error(400, "Invalid JSON")
        idempotency_key = request.headers.get("Idempotency-Key", "").strip()
        if len(idempotency_key) > 255 or any(not 33 <= ord(char) <= 126 for char in idempotency_key):
            return error(400, "Idempotency-Key must be 1-255 visible ASCII characters", "invalid_idempotency_key")
        raw_input = body.get("input")
        if not raw_input:
            return error(400, "Missing 'input' field")
        task = raw_input
        if isinstance(raw_input, list):
            task = raw_input[-1].get("content") if isinstance(raw_input[-1], dict) else None
        if not isinstance(task, str) or not task:
            return error(400, "No user message found in input")

        session_key = request.headers.get("X-Hermes-Session-Key", "").strip()
        fingerprint = json.dumps({"body": body, "gateway_session_key": session_key}, sort_keys=True)
        original = idempotency.get(idempotency_key)
        if original is not None and time.time() - original[1].updated_at < RETENTION_SECONDS:
            if original[0] != fingerprint:
                return error(409, "Idempotency-Key was already used with a different request payload", "idempotency_key_conflict")
            return accepted(original[1], session_key, replayed=True)

        run_id = f"run_{uuid4().hex}"
        session_id = body.get("session_id") or run_id
        run = Run(run_id, session_id, sessions[session_id], body.get("model") or MODEL)
        sessions[session_id] += 1
        runs[run.id] = run
        if idempotency_key:
            idempotency[idempotency_key] = (fingerprint, run)
        job = asyncio.create_task(execute(run, task, step, slow_step))
        tasks.add(job)
        job.add_done_callback(tasks.discard)
        return accepted(run, session_key, replayed=False)

    @app.get("/v1/runs/{run_id}")
    async def status(run_id: str):
        run = runs.get(run_id)
        return run.snapshot() if run else run_not_found(run_id)

    @app.get("/v1/runs/{run_id}/events")
    async def events(run_id: str, request: Request):
        run = runs.get(run_id)
        if run is None:
            return run_not_found(run_id)
        raw = request.headers.get("Last-Event-ID") or request.query_params.get("last_seq")
        try:
            after = max(-1, int(raw)) if raw is not None else -1
        except ValueError:
            after = -1
        return StreamingResponse(
            event_stream(run, after, keepalive, resuming=raw is not None), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/v1/runs/{run_id}/stop")
    async def stop(run_id: str):
        run = runs.get(run_id)
        if run is None:
            return run_not_found(run_id)
        if run.status in TERMINAL:
            return run.snapshot()
        run.status = "stopping"
        run.pending = None
        run.stop_requested.set()
        run.notify()
        return {"run_id": run.id, "status": "stopping", "admission_id": run.admission_id}

    async def respond(run_id: str, request: Request, kind: str):
        run = runs.get(run_id)
        if run is None:
            return run_not_found(run_id)
        body = await read_body(request)
        return run.respond(kind, body) if body is not None else error(400, "Invalid JSON")

    @app.post("/v1/runs/{run_id}/approval")
    async def approval(run_id: str, request: Request):
        return await respond(run_id, request, "approval")

    @app.post("/v1/runs/{run_id}/clarify")
    async def clarify(run_id: str, request: Request):
        return await respond(run_id, request, "clarify")

    return app


def run_not_found(run_id: str):
    return error(404, f"Run not found: {run_id}", "run_not_found")


async def read_body(request: Request) -> dict | None:
    try:
        body = await request.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def accepted(run: Run, session_key: str, *, replayed: bool) -> JSONResponse:
    headers = {"Idempotency-Replayed": "true"} if replayed else {}
    if session_key:
        headers["X-Hermes-Session-Key"] = session_key
    return JSONResponse(
        {"run_id": run.id, "status": run.status if replayed else "started", "replayed": replayed},
        status_code=202, headers=headers,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8642)
    parser.add_argument("--key", default=os.getenv("FAKE_HERMES_KEY"))
    args = parser.parse_args()
    if not args.key:
        parser.error("set --key or FAKE_HERMES_KEY")
    uvicorn.run(create_app(args.key), host="127.0.0.1", port=args.port, timeout_graceful_shutdown=2)


if __name__ == "__main__":
    main()
