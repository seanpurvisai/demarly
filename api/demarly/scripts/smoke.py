"""Exercise a running local Demarly API via REST and the official MCP client."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from typing import Any
from uuid import uuid4

import httpx
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

SMOKE_SCOPES = ["kb:read", "connectors:read", "connectors:write", "handoffs:work"]


def require(condition: Any, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


@contextmanager
def step(name: str) -> Iterator[None]:
    try:
        yield
    except Exception as exc:
        print(f"FAIL {name} - {exc}", flush=True)
        raise
    print(f"PASS {name}", flush=True)


async def request(http: httpx.AsyncClient, method: str, path: str, **kwargs: Any) -> Any:
    response = await http.request(method, path, **kwargs)
    response.raise_for_status()
    return response.json()


async def wait_for[T](check: Callable[[], Awaitable[T | None]], description: str, *, seconds: float = 20) -> T:
    try:
        async with asyncio.timeout(seconds):
            while True:
                found = await check()
                if found is not None:
                    return found
                await asyncio.sleep(0.15)
    except TimeoutError as exc:
        raise RuntimeError(f"Timed out waiting for {description}.") from exc


@asynccontextmanager
async def mcp_client(api: str, link: dict, token: str, *, origin: str | None = None) -> AsyncIterator[Client]:
    url = f"{api.rstrip('/')}/mcp/l/{link['public_id']}"
    headers = {"Authorization": f"Bearer {token}"}
    if origin is not None:
        headers["Origin"] = origin
    async with (
        httpx2.AsyncClient(headers=headers, timeout=15, trust_env=False) as http,
        Client(streamable_http_client(url, http_client=http)) as client,
    ):
        yield client


async def call(client: Client, name: str, **arguments: Any) -> dict:
    result = await client.call_tool(name, arguments)
    data = result.structured_content
    require(not result.is_error and isinstance(data, dict), f"{name} failed: {data}")
    return data


async def make_mailbox(http: httpx.AsyncClient, name: str, capabilities: str) -> tuple[dict, str, dict]:
    link = await request(
        http,
        "POST",
        "/api/links",
        json={"kind": "custom", "label": name, "scopes": SMOKE_SCOPES, "write_policy": "require_approval"},
    )
    token = await request(http, "POST", f"/api/links/{link['id']}/tokens", json={"name": name, "ttl_days": 1})
    agent = await request(
        http,
        "POST",
        "/api/agents",
        json={"name": name, "capabilities": capabilities, "link_id": link["id"], "adapter_type": "mailbox"},
    )
    return link, token["secret"], agent


async def post_thread(http: httpx.AsyncClient, title: str, text: str) -> str:
    thread = await request(http, "POST", "/api/desk/threads", json={"title": title})
    await request(http, "POST", f"/api/desk/threads/{thread['id']}/messages", json={"text": text})
    return thread["id"]


async def thread_message(http: httpx.AsyncClient, thread_id: str, kind: str) -> dict:
    async def find() -> dict | None:
        messages = await request(http, "GET", f"/api/desk/threads/{thread_id}/messages")
        return next((message for message in messages if message["kind"] == kind), None)

    return await wait_for(find, f"a {kind} message in thread {thread_id}")


async def finish_mailbox(client: Client, handoff: dict, summary: str) -> dict:
    ref = handoff["public_id"]

    async def inbox_item() -> dict | None:
        inbox = await call(client, "handoff_inbox", agent=handoff["agent_name"])
        return next((item for item in inbox["items"] if item["id"] == ref), None)

    await wait_for(inbox_item, f"{ref} in the mailbox")
    brief = await call(client, "handoff_read", id=ref)
    require(brief["brief"] == handoff["brief"], "Mailbox and Desk disagree about the brief.")
    accepted = await call(client, "handoff_accept", id=ref)
    require(accepted["state"] == "accepted", f"Unexpected accept state: {accepted['state']}.")
    progress = await call(client, "handoff_progress", id=ref, message="Checking the supplied context.")
    require(progress["state"] == "working", f"Unexpected progress state: {progress['state']}.")
    finished = await call(client, "handoff_finish", id=ref, result={"summary": summary})
    require(finished["state"] == "done", f"Unexpected finish state: {finished['state']}.")
    return brief


async def assert_thread_result(http: httpx.AsyncClient, thread_id: str, summary: str) -> None:
    messages = await request(http, "GET", f"/api/desk/threads/{thread_id}/messages")
    last = messages[-1]
    require(
        last["kind"] == "result" and last["data"].get("outcome") == "done" and last["body"] == summary,
        "The thread did not end with the mailbox result.",
    )


async def smoke(api: str) -> None:
    tag = uuid4().hex[:10]
    keyword = f"smoke{tag}"
    async with httpx.AsyncClient(base_url=api, timeout=15, trust_env=False) as http:
        with step("API health and offline connector provider"):
            await request(http, "GET", "/api/health")
            provider = await request(http, "GET", "/api/connectors/provider")
            require(provider["name"] == "fake", "Start the local API with the offline connector provider.")
        with step("Create two mailbox agents, links, and bearer tokens"):
            link, token, worker = await make_mailbox(http, f"Smoke {tag} Alpha", keyword)
            other_link, other_token, other_worker = await make_mailbox(http, f"Smoke {tag} Beta", keyword)
        with step("Upload and ingest a knowledge document"):
            title = f"Smoke knowledge {tag}"
            sources = await request(
                http,
                "POST",
                "/api/knowledge/sources",
                files=[
                    ("files", (f"{title}.md", f"# {title}\n\n{keyword} identifies this smoke run.", "text/markdown"))
                ],
            )

            async def ready_source() -> dict | None:
                source = await request(http, "GET", f"/api/knowledge/sources/{sources[0]['id']}")
                require(source["status"] != "failed", f"Ingest failed: {source.get('error')}")
                return source if source["status"] == "ready" else None

            source = await wait_for(ready_source, "knowledge ingest")
        with step("Connect demo Tasks and authorize the smoke link"):
            connections = await request(http, "GET", "/api/connectors/connections")
            connection = next((row for row in connections if row["toolkit"] == "tasks"), None)
            if connection is None:
                connected = await request(
                    http,
                    "POST",
                    "/api/connectors/connections",
                    json={"toolkit": "tasks", "return_url": f"{api.rstrip('/')}/connectors"},
                )
                connection = connected["connection"]
            require(connection["status"] == "connected", "Demo Tasks is not connected.")
            await request(
                http,
                "PUT",
                "/api/connectors/grants",
                json={
                    "link_id": link["id"],
                    "resource_type": "connector",
                    "resource_key": "tasks",
                    "mode": "read_write",
                },
            )

        async with mcp_client(api, link, token) as client, mcp_client(api, other_link, other_token) as other:
            with step("MCP demarly_whoami for both links"):
                for sdk, expected_link, expected_worker in ((client, link, worker), (other, other_link, other_worker)):
                    identity = await call(sdk, "demarly_whoami")
                    require(identity["link"]["id"] == expected_link["public_id"], "Wrong MCP link.")
                    require(
                        any(agent["public_id"] == expected_worker["public_id"] for agent in identity["agents"]),
                        "The worker is missing from its link.",
                    )
            with step("Both workers check their MCP mailboxes"):
                await call(client, "handoff_inbox", agent=worker["name"])
                await call(other, "handoff_inbox", agent=other_worker["name"])
            with step("MCP kb_search finds the uploaded source"):
                search = await call(client, "kb_search", query=keyword)
                hit = next((hit for hit in search["hits"] if hit["page_id"] == source["page_id"]), None)
                require(hit, "Search did not return the uploaded source.")
            with step("MCP connectors_search lists the demo read and write"):
                tools = await call(client, "connectors_search", toolkit="tasks", query="task")
                require(
                    {"TASKS_LIST_TASKS", "TASKS_CREATE_TASK"} <= {row["slug"] for row in tools["tools"]},
                    "Tasks search did not return the expected tools.",
                )
            with step("MCP connectors_execute reads demo tasks"):
                read = await call(client, "connectors_execute", tool="TASKS_LIST_TASKS")
                require(read["status"] == "executed", "The demo read did not execute.")
            with step("MCP write waits for approval"):
                write = await call(client, "connectors_execute", tool="TASKS_CREATE_TASK", arguments={"title": title})
                require(write["status"] == "pending_approval", "The demo write did not wait for approval.")
                request_id = write["request_id"]
            with step("REST approval executes the demo write"):
                pending = await request(http, "GET", "/api/approvals", params={"status": "pending"})
                approval = next((row for row in pending if row["public_id"] == request_id), None)
                require(approval, "The MCP approval was missing from REST.")
                approval = await request(http, "POST", f"/api/approvals/{approval['id']}/approve")
                require(approval["status"] == "executed", f"Approval failed: {approval.get('error')}")
            with step("MCP connectors_result returns the approved outcome"):
                outcome = await call(client, "connectors_result", request_id=request_id)
                require(outcome["status"] == "executed" and outcome["result"], "The write outcome was missing.")
            with step("Desk routes a mention and exposes the original context"):
                thread = await post_thread(http, f"Smoke delegation {tag}", f"@{worker['name']} {keyword}")
                card = await thread_message(http, thread, "handoff")
                handoff = card["data"]["handoff"]
                require(handoff["agent_id"] == worker["id"], "Desk routed the mention to the wrong agent.")
                citation = hit["citation_id"]
                context = handoff["context"]
                require(
                    context["citation_titles"].get(citation) == hit["page_title"], "The citation title was missing."
                )
            with step("MCP mailbox completes the handoff and Desk shows the result"):
                summary = f"Smoke delegation complete {tag}"
                brief = await finish_mailbox(client, handoff, summary)
                require(citation in brief["citations"], "The worker did not receive the citation.")
                await assert_thread_result(http, thread, summary)
            with step("Desk asks for a routing choice and accepts its resolution"):
                thread = await post_thread(http, f"Smoke choice {tag}", f"Use {keyword}")
                choice = await thread_message(http, thread, "choice")
                candidates = {item["agent_id"] for item in choice["data"]["candidates"]}
                require({worker["id"], other_worker["id"]} <= candidates, "The choice omitted a smoke worker.")
                resolved = await request(
                    http,
                    "POST",
                    f"/api/orchestrator/choices/{choice['id']}",
                    json={
                        "agent_id": other_worker["id"],
                    },
                )
                require(resolved["handoff"]["agent_id"] == other_worker["id"], "Desk ignored the selection.")
            with step("MCP mailbox completes the resolved choice"):
                summary = f"Smoke choice complete {tag}"
                await finish_mailbox(other, resolved["handoff"], summary)
                await assert_thread_result(http, thread, summary)
    print(f"PASS smoke run {tag}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8151")
    args = parser.parse_args()
    try:
        asyncio.run(smoke(args.api))
    except Exception as exc:
        print(f"FAIL smoke run - {exc}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
