"""A local worker that pulls Demarly handoffs over Streamable HTTP MCP."""

import argparse
import asyncio
import json
import logging
import math
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from typing import Annotated, Literal
from urllib.parse import unquote, urlsplit

import uvicorn
from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .demarly_tools import DemarlyTools, ToolError, connect
from .local_http import check_bearer

LOG = logging.getLogger(__name__)
MODES = ("auto", "happy", "ask", "fail", "slow")
TERMINAL = {"done", "failed", "cancelled", "stop_requested", "expired"}
WAKE_LIMIT = 4096


class Wake(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_: Literal["demarly.wake.v1"] = Field(alias="schema")
    kind: Literal["inbox_updated", "verify", "revoked"]
    link: str
    agent: str
    handoff: str | None = None
    correlation: str


@dataclass
class MailboxAgent:
    url: str
    token: str
    name: str
    mode: str = "auto"
    slow_step: float = 5.0
    waiting_on: str | None = None

    @property
    def link(self) -> str:
        return unquote(urlsplit(self.url).path.rstrip("/").rsplit("/", 1)[-1])

    async def verify(self) -> dict:
        async with connect(self.url, self.token) as tools:
            return await tools.whoami()

    def scenarios(self, brief: str) -> set[str]:
        markers = {mode for mode in ("ask", "fail", "slow") if f"[{mode}]" in brief}
        return markers or {self.mode}

    async def work(self, tools: DemarlyTools, id: str, detail: dict) -> bool:
        brief = detail["brief"]
        scenarios = self.scenarios(brief)
        answer = detail.get("answer")
        await tools.progress(id, "Reviewing the handoff")
        if "ask" in scenarios and answer is None:
            await tools.ask(id, "What detail should I include?")
            self.waiting_on = id
            return False
        await tools.progress(id, "Working on the brief")
        if "slow" in scenarios:
            for step in range(1, 5):
                await asyncio.sleep(self.slow_step)
                await tools.progress(id, f"Simulated work step {step} of 4")
        if "fail" in scenarios:
            await tools.fail(id, "Scripted mailbox failure")
            return True

        result = {"summary": f"{self.name} completed: {brief}"}
        if answer is not None:
            result["summary"] += f". Clarification: {answer}."
        if "[kb]" in brief:
            hits = await tools.search(brief.replace("[kb]", "").strip() or brief)
            result["citations"] = [hit["citation_id"] for hit in hits.get("records", [])]
        await tools.progress(id, "Preparing the result")
        await tools.finish(id, result)
        return True

    async def resume(self, tools: DemarlyTools, id: str, detail: dict) -> bool:
        if detail.get("state") in TERMINAL:
            return True
        if detail.get("agent", self.name) != self.name:
            return True
        if detail.get("answer") is None:
            self.waiting_on = id
            return False
        return await self.work(tools, id, detail)

    async def drain(self) -> None:
        async with connect(self.url, self.token) as tools:
            if self.waiting_on is not None:
                id = self.waiting_on
                if not await self.resume(tools, id, await tools.read(id)):
                    return
                self.waiting_on = None

            after = None
            cursors: set[str] = set()
            while True:
                page = await tools.inbox(self.name, after)
                for item in page["items"]:
                    if item["agent"] != self.name or item["state"] in TERMINAL:
                        continue
                    id = item["id"]
                    detail = await tools.read(id)
                    state = detail.get("state", item["state"])
                    if detail.get("agent", self.name) != self.name or state in TERMINAL:
                        continue
                    if state == "needs_input":
                        if not await self.resume(tools, id, detail):
                            return
                        continue
                    if state in {"queued", "sent"}:
                        await tools.accept(id)
                    if not await self.work(tools, id, detail):
                        return
                after = page.get("cursor")
                if not after:
                    return
                if after in cursors:
                    raise ToolError("handoff_inbox repeated a pagination cursor")
                cursors.add(after)


async def run_worker(agent: MailboxAgent, wake: asyncio.Event, poll: float | None) -> None:
    while True:
        try:
            await asyncio.wait_for(wake.wait(), timeout=poll)
        except TimeoutError:
            pass
        wake.clear()
        try:
            await agent.drain()
        except (ExceptionGroup, ToolError):
            LOG.exception("Mailbox check failed")


def create_app(agent: MailboxAgent, wake_key: str, poll: float | None = None) -> FastAPI:
    wake = asyncio.Event()
    revoked = False
    worker: asyncio.Task | None = None

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        nonlocal worker
        if poll is not None:
            wake.set()
        worker = asyncio.create_task(run_worker(agent, wake, poll))
        try:
            yield
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker

    app = FastAPI(lifespan=lifespan, openapi_url=None, redirect_slashes=False)

    @app.post("/wake")
    async def receive_wake(
        request: Request, authorization: Annotated[str | None, Header()] = None
    ) -> dict:
        nonlocal revoked
        check_bearer(authorization, wake_key)
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > WAKE_LIMIT:
                raise HTTPException(413, "Wake payload exceeds 4 KiB")
            body.extend(chunk)
        try:
            message = Wake.model_validate_json(body)
        except ValidationError as exc:
            raise HTTPException(422, "Invalid demarly.wake.v1 payload") from exc
        if (message.link, message.agent) != (agent.link, agent.name):
            raise HTTPException(404, "Wake is addressed to another link or agent")
        if revoked:
            raise HTTPException(410, "Mailbox link revoked")
        if message.kind == "verify":
            try:
                await agent.verify()
            except Exception as exc:
                raise HTTPException(502, "MCP verification failed") from exc
        elif message.kind == "revoked":
            revoked = True
            if worker is not None:
                worker.cancel()
        else:
            wake.set()
        return {"status": "ok"}

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mcp-url", default=os.getenv("DEMARLY_MCP_URL"))
    parser.add_argument("--token", default=os.getenv("DEMARLY_MCP_TOKEN"))
    parser.add_argument("--agent", default=os.getenv("DEMARLY_AGENT_NAME", "Mailbox demo"))
    parser.add_argument("--mode", choices=MODES, default=os.getenv("DEMARLY_MAILBOX_MODE", "auto"))
    parser.add_argument("--wake-key", default=os.getenv("DEMARLY_WAKE_KEY"))
    parser.add_argument("--port", type=int, default=8643)
    parser.add_argument("--poll", type=float, default=os.getenv("DEMARLY_POLL_SECONDS"))
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if not args.mcp_url or not args.token or not args.agent:
        parser.error("set the MCP URL, token and agent name by flag or environment")
    url = urlsplit(args.mcp_url)
    if (
        url.scheme not in {"http", "https"}
        or not url.hostname
        or not url.path.startswith("/mcp/l/")
    ):
        parser.error("MCP URL must use HTTP(S) and the /mcp/l/<link_public_id> path")
    if args.mode not in MODES:
        parser.error(f"mode must be one of {', '.join(MODES)}")
    if args.poll is not None and (not math.isfinite(args.poll) or args.poll <= 0):
        parser.error("--poll must be positive and finite")
    agent = MailboxAgent(args.mcp_url, args.token, args.agent, args.mode)
    if args.verify:
        print(json.dumps(asyncio.run(agent.verify()), indent=2))
        return
    if not args.wake_key:
        parser.error("set --wake-key or DEMARLY_WAKE_KEY")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    uvicorn.run(
        create_app(agent, args.wake_key, args.poll),
        host="127.0.0.1",
        port=args.port,
        timeout_graceful_shutdown=2,
    )


if __name__ == "__main__":
    main()
