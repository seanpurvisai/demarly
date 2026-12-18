"""Exercise the development deployment using an expendable database."""

import argparse
import asyncio
import json
import os
import re
from getpass import getpass
from uuid import uuid4

import httpx
from websockets.asyncio.client import connect


async def smoke(api: str, web: str, password: str) -> None:
    async with (
        httpx.AsyncClient(base_url=api, headers={"Origin": api}, timeout=30) as client,
        httpx.AsyncClient(base_url=web, timeout=30) as browser,
    ):
        health = (await client.get("/api/health")).raise_for_status().json()
        assert health["db"]["ok"] and health["events"]["connected"] and health["jobs"]["worker"], health
        assert not health["migrations"]["pending"], health
        print(f"API health 200, worker running, {health['migrations']['applied']} migrations applied")

        page = (await browser.get("/login")).raise_for_status()
        assert "text/html" in page.headers["content-type"] and "Demarly" in page.text
        stylesheet = re.search(r'href="(/_next/static/[^"]+\.css)"', page.text)
        assert stylesheet
        (await browser.get(stylesheet[1])).raise_for_status()
        print("Next.js login page and stylesheet 200")

        assert (await client.get("/api/me")).status_code == 401
        login = (await client.post("/api/auth/login", json={"password": password})).raise_for_status()
        assert login.status_code == 204 and "Secure" in login.headers["set-cookie"]
        # Send the Secure cookie explicitly because the local test listens on loopback HTTP.
        client.headers["Cookie"] = login.headers["set-cookie"].split(";", 1)[0]
        (await client.get("/api/me")).raise_for_status()
        print("Owner login 204 and authenticated API request 200")

        link = (
            (await client.post("/api/links", json={"kind": "custom", "label": "Deploy smoke", "auth_mode": "oauth"}))
            .raise_for_status()
            .json()
        )
        mcp_path = f"/mcp/l/{link['public_id']}"
        challenge = await client.get(mcp_path)
        assert challenge.status_code == 401 and challenge.headers["www-authenticate"].startswith("Bearer ")
        metadata_url = re.search(r'resource_metadata="([^"]+)"', challenge.headers["www-authenticate"])
        assert metadata_url and metadata_url[1] == f"{api}/.well-known/oauth-protected-resource{mcp_path}"
        metadata = (await client.get(metadata_url[1])).raise_for_status().json()
        assert metadata["resource"] == f"{api}{mcp_path}"
        print("MCP 401 Bearer challenge and protected resource metadata 200")

        authorize = await client.get("/oauth/authorize")
        assert authorize.is_redirect
        assert authorize.headers["location"].startswith(f"{web}/oauth/authorize?error=")
        (await browser.get(authorize.headers["location"])).raise_for_status()
        print("OAuth authorization redirect reaches the Next.js consent page")

        thread = (await client.post("/api/desk/threads", json={"title": "Deploy smoke"})).raise_for_status().json()
        path = f"/api/desk/threads/{thread['id']}"
        text = f"SSE smoke {uuid4()}"
        async with client.stream("GET", f"{path}/events") as stream:
            stream.raise_for_status()
            assert stream.headers["content-type"].startswith("text/event-stream")
            (await client.post(f"{path}/messages", json={"text": text})).raise_for_status()
            async with asyncio.timeout(20):
                async for line in stream.aiter_lines():
                    if line.startswith("data: ") and text in line:
                        break
                else:
                    raise AssertionError("SSE stream closed before delivering the new message")
        print("Authenticated SSE 200 delivered a live message")

        bridge = (
            (await client.post("/api/bridge/links", json={"label": "Deploy WebSocket smoke"})).raise_for_status().json()
        )
        device = (await client.post("/api/bridge/enroll", json={"code": bridge["code"]})).raise_for_status().json()
        async with connect(
            f"ws{api.removeprefix('http')}{device['websocket_path']}",
            subprotocols=["demarly.bridge.v1"],
            additional_headers={"Authorization": f"Bearer {device['credential']}"},
        ) as socket:
            assert socket.subprotocol == "demarly.bridge.v1"
            await socket.send(
                json.dumps(
                    {
                        "schema": "demarly.bridge.v1",
                        "type": "hello",
                        "instance_id": str(uuid4()),
                        "harnesses": [],
                        "concurrency": 1,
                    }
                )
            )
            assert json.loads(await asyncio.wait_for(socket.recv(), timeout=10))["type"] == "welcome"
        print("Bridge WebSocket upgraded and returned welcome")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://localhost:18100")
    parser.add_argument("--web", default="http://localhost:13100")
    args = parser.parse_args()
    password = os.environ.get("DEMARLY_DEPLOYTEST_PASSWORD") or getpass("Local deployment test password: ")
    asyncio.run(smoke(args.api.rstrip("/"), args.web.rstrip("/"), password))
