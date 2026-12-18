"""The simulator's MCP transport and Demarly tool argument shapes."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import TextContent


class ToolError(RuntimeError):
    pass


class DemarlyTools:
    def __init__(self, session: ClientSession):
        self.session = session

    async def _call(self, name: str, **arguments: object) -> dict:
        response = await self.session.call_tool(name, arguments)
        if response.isError:
            raise ToolError(f"{name} returned an MCP tool error")
        if response.structuredContent is not None:
            return response.structuredContent
        for content in response.content:
            if isinstance(content, TextContent):
                try:
                    data = json.loads(content.text)
                except json.JSONDecodeError:
                    continue
                if isinstance(data, dict):
                    return data
        raise ToolError(f"{name} did not return a JSON object")

    async def whoami(self) -> dict:
        return await self._call("demarly_whoami")

    async def inbox(self, agent: str, after: str | None = None) -> dict:
        args = {"agent": agent}
        if after is not None:
            args["after"] = after
        return await self._call("handoff_inbox", **args)

    async def read(self, id: str) -> dict:
        return await self._call("handoff_read", id=id)

    async def accept(self, id: str) -> None:
        await self._call("handoff_accept", id=id)

    async def progress(self, id: str, message: str) -> None:
        await self._call("handoff_progress", id=id, message=message)

    async def ask(self, id: str, question: str) -> None:
        await self._call("handoff_ask", id=id, question=question)

    async def finish(self, id: str, result: dict) -> None:
        await self._call("handoff_finish", id=id, result=result)

    async def fail(self, id: str, error: str) -> None:
        await self._call("handoff_fail", id=id, error=error)

    async def search(self, query: str, limit: int = 8) -> dict:
        return await self._call("kb_search", query=query, limit=limit)


@asynccontextmanager
async def connect(url: str, token: str) -> AsyncIterator[DemarlyTools]:
    async with (
        httpx.AsyncClient(
            headers={"Authorization": f"Bearer {token}"},
            timeout=httpx.Timeout(10, read=30),
            trust_env=False,
        ) as http,
        streamable_http_client(url, http_client=http) as (receive, send, _),
        ClientSession(receive, send) as session,
    ):
        await session.initialize()
        yield DemarlyTools(session)
