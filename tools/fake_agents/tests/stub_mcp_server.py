"""In-memory MCP server for mailbox integration tests and local demos."""

import argparse
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime

import uvicorn
from fastapi import HTTPException
from mcp.server.fastmcp import FastMCP
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from fake_agents.local_http import check_bearer


@dataclass
class Handoff:
    id: str
    agent: str
    brief: str
    state: str = "sent"
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    question: str | None = None
    answer: str | None = None
    progress: list[str] = field(default_factory=list)
    result: dict | None = None
    error: str | None = None


@dataclass
class StubMailbox:
    handoffs: list[Handoff] = field(default_factory=list)
    calls: list[tuple[str, dict]] = field(default_factory=list)
    page_size: int = 20

    def app(self, token: str, link: str = "lnk_stub"):
        mcp = FastMCP(
            "Demarly mailbox stub",
            streamable_http_path=f"/mcp/l/{link}",
            stateless_http=True,
            json_response=True,
        )

        def record(name: str, **arguments):
            self.calls.append((name, arguments))

        def get(id: str) -> Handoff:
            for handoff in self.handoffs:
                if handoff.id == id:
                    return handoff
            raise ValueError("Unknown handoff")

        @mcp.tool()
        async def demarly_whoami() -> dict:
            record("demarly_whoami")
            return {
                "label": "Mail stub",
                "agents": sorted({handoff.agent for handoff in self.handoffs}),
                "scopes": ["handoffs:work", "kb:read"],
            }

        @mcp.tool()
        async def handoff_inbox(agent: str | None = None, after: str | None = None) -> dict:
            supplied = {
                key: value
                for key, value in {"agent": agent, "after": after}.items()
                if value is not None
            }
            record("handoff_inbox", **supplied)
            visible = []
            for index, handoff in enumerate(self.handoffs):
                if index < int(after or 0) or (agent and handoff.agent != agent):
                    continue
                follow_up = handoff.state == "needs_input" and handoff.answer is not None
                if handoff.state in {"queued", "sent"} or follow_up:
                    visible.append(
                        (
                            index,
                            {
                                "id": handoff.id,
                                "agent": handoff.agent,
                                "title": "Simulated task",
                                "created_at": handoff.created_at,
                                "state": handoff.state,
                                "kind": "follow_up" if follow_up else "new",
                            },
                        )
                    )
            page = visible[: self.page_size]
            return {
                "items": [item for _, item in page],
                "cursor": str(page[-1][0] + 1) if len(visible) > self.page_size else None,
            }

        @mcp.tool()
        async def handoff_read(id: str) -> dict:
            record("handoff_read", id=id)
            handoff = get(id)
            return {
                "id": id,
                "agent": handoff.agent,
                "state": handoff.state,
                "brief": handoff.brief,
                "thread_summary": "Stub handoff",
                "citation_ids": [],
                "attachments": [],
                "answer": handoff.answer,
            }

        @mcp.tool()
        async def handoff_accept(id: str) -> dict:
            record("handoff_accept", id=id)
            handoff = get(id)
            if handoff.state not in {"queued", "sent"}:
                raise ValueError("Handoff is not available to accept")
            if any(
                other.agent == handoff.agent
                and other.state in {"accepted", "working", "needs_input"}
                for other in self.handoffs
            ):
                raise ValueError("Agent already has an active handoff")
            handoff.state = "accepted"
            return {"state": handoff.state}

        @mcp.tool()
        async def handoff_progress(id: str, message: str) -> dict:
            record("handoff_progress", id=id, message=message)
            handoff = get(id)
            if handoff.state == "needs_input" and handoff.answer is None:
                raise ValueError("Handoff is awaiting an answer")
            if handoff.state not in {"accepted", "working", "needs_input"}:
                raise ValueError("Handoff is not active")
            handoff.state = "working"
            handoff.progress.append(message)
            return {"state": handoff.state, "answer": handoff.answer}

        @mcp.tool()
        async def handoff_ask(id: str, question: str) -> dict:
            record("handoff_ask", id=id, question=question)
            handoff = get(id)
            if handoff.state != "working":
                raise ValueError("Handoff is not working")
            handoff.state = "needs_input"
            handoff.question = question
            return {"state": handoff.state}

        @mcp.tool()
        async def handoff_finish(id: str, result: dict) -> dict:
            record("handoff_finish", id=id, result=result)
            handoff = get(id)
            if handoff.state != "working":
                raise ValueError("Handoff is not working")
            handoff.state = "done"
            handoff.result = result
            return {"state": handoff.state}

        @mcp.tool()
        async def handoff_fail(id: str, error: str) -> dict:
            record("handoff_fail", id=id, error=error)
            handoff = get(id)
            if handoff.state != "working":
                raise ValueError("Handoff is not working")
            handoff.state = "failed"
            handoff.error = error
            return {"state": handoff.state}

        @mcp.tool()
        async def kb_search(query: str, limit: int = 8) -> dict:
            record("kb_search", query=query, limit=limit)
            return {"records": [{"citation_id": "stub-citation", "text": "Simulated record"}]}

        app = mcp.streamable_http_app()

        async def authorize(request: Request, call_next):
            try:
                check_bearer(request.headers.get("authorization"), token)
            except HTTPException as exc:
                return JSONResponse({"detail": exc.detail}, exc.status_code, headers=exc.headers)
            return await call_next(request)

        app.add_middleware(BaseHTTPMiddleware, dispatch=authorize)
        return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8644)
    parser.add_argument("--token", default=os.getenv("DEMARLY_MCP_TOKEN"))
    parser.add_argument("--agent", default="Mailbox demo")
    parser.add_argument("--brief", default="[kb] Summarize the simulated record")
    args = parser.parse_args()
    if not args.token:
        parser.error("set --token or DEMARLY_MCP_TOKEN")
    stub = StubMailbox([Handoff("ho_demo", args.agent, args.brief)])
    uvicorn.run(stub.app(args.token), host="127.0.0.1", port=args.port, timeout_graceful_shutdown=2)


if __name__ == "__main__":
    main()
