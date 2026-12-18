import asyncio
import json
from datetime import datetime
from uuid import UUID, uuid4

import pytest

from demarly import secrets
from demarly.config import get_settings
from demarly.core import links
from demarly.events import TOPIC_TENANT, subscription

LINK_FIELDS = {
    "id",
    "public_id",
    "kind",
    "label",
    "status",
    "scopes",
    "auth_mode",
    "write_policy",
    "wake",
    "mcp_url",
    "agent_count",
    "token_count",
    "last_seen_at",
    "last_check_in_at",
    "created_at",
}
TOKEN_FIELDS = {"id", "link_id", "name", "scopes", "expires_at", "revoked_at", "last_used_at", "created_at"}


async def test_link_lifecycle_and_activity(client, db, tenant):
    key = "test-fixture-wake-key"
    url = "http://127.0.0.1:8120/wake"
    assert (await client.get("/api/links")).json() == []
    async with subscription(tenant, [TOPIC_TENANT]) as sub:
        response = await client.post(
            "/api/links",
            json={
                "kind": "grok",
                "label": " Grok account ",
                "wake": {"url": url, "key": key},
            },
        )
        assert response.status_code == 201, response.text
        link = response.json()
        while (event := await asyncio.wait_for(sub.get(), 3)).event != "link":
            pass
        assert event.payload == {"link": link}
    link_id = UUID(link["id"])
    path = f"/api/links/{link_id}"
    assert set(link) == LINK_FIELDS
    assert link["label"] == "Grok account"
    assert link["status"] == "pending"
    assert link["scopes"] == sorted(links.SCOPES - {"handoffs:delegate"})
    assert link["auth_mode"] == "token"
    assert link["write_policy"] == "require_approval"
    assert link["mcp_url"] == f"{get_settings().public_api_url.rstrip('/')}/mcp/l/{link['public_id']}"
    assert link["wake"] == {"url": url, "has_key": True}
    assert link["agent_count"] == link["token_count"] == 0
    assert key not in response.text
    assert (await links.get_link(tenant, link_id))["wake"] == {"url": url}
    assert await secrets.get_secret(tenant, f"link/{link_id}/wake_key") == key
    assert (await client.get(path)).json() == link

    await links.update_link(tenant, link_id, config={"retained": {"value": True}})
    update = await client.patch(
        path,
        json={
            "label": "Changed",
            "scopes": ["kb:read"],
            "write_policy": "allow",
            "status": "disabled",
        },
    )
    assert update.status_code == 200, update.text
    assert update.json() == {
        **link,
        "label": "Changed",
        "scopes": ["kb:read"],
        "status": "disabled",
        "write_policy": "allow",
    }
    assert (await links.get_link(tenant, link_id))["config"] == {"retained": {"value": True}, "write_policy": "allow"}

    changed_key = "test-fixture-rotated-key"
    rotated = await client.patch(path, json={"wake": {"url": url, "key": changed_key}})
    assert rotated.json()["wake"] == {"url": url, "has_key": True}
    assert changed_key not in rotated.text
    assert await secrets.get_secret(tenant, f"link/{link_id}/wake_key") == changed_key
    assert (await client.patch(path, json={"wake": None})).json()["wake"] is None
    assert await secrets.get_secret(tenant, f"link/{link_id}/wake_key") is None
    assert (await client.get("/api/links")).json() == [(await client.get(path)).json()]

    attached = await client.post(
        "/api/agents", json={"name": "Bot", "link_id": str(link_id), "adapter_type": "mailbox"}
    )
    assert attached.status_code == 201, attached.text
    token = await client.post(f"{path}/tokens", json={"name": "To revoke"})
    assert token.status_code == 201, token.text
    counted = (await client.get(path)).json()
    assert (counted["agent_count"], counted["token_count"]) == (1, 1)
    removed = await client.delete(path)
    assert removed.status_code == 204 and not removed.content
    assert (await client.delete(path)).status_code == 204
    assert (await client.get("/api/links")).json() == []
    assert (await client.get(path)).json()["status"] == "revoked"
    assert (await client.get(f"/api/agents/{attached.json()['id']}")).json()["link_id"] is None
    assert (await client.get(f"{path}/tokens")).json()[0]["revoked_at"] is not None
    assert (await client.patch(path, json={"status": "active"})).json()["error"]["code"] == "link_revoked"
    assert (await client.post(f"{path}/tokens", json={"name": "Too late"})).status_code == 400
    activity = await db.fetch("SELECT action, details FROM activity_log WHERE tenant_id = $1 ORDER BY seq", tenant)
    assert [row["action"] for row in activity if row["action"].startswith(("link.", "token."))] == [
        "link.created",
        "link.updated",
        "link.updated",
        "link.updated",
        "token.created",
        "token.revoked",
        "link.revoked",
    ]
    assert not any(value in str(activity) for value in (key, changed_key, token.json()["secret"]))


async def test_tokens_return_secret_once_and_preserve_scope_limits(client, tenant, make_link):
    link = await make_link(scopes=["kb:read", "handoffs:work"])
    another_link = await make_link()
    path = f"/api/links/{link['id']}/tokens"
    assert (await client.get(path)).json() == []
    response = await client.post(path, json={"name": "No expiry", "ttl_days": None, "scopes": ["kb:read"]})
    assert response.status_code == 201, response.text
    assert response.headers["Cache-Control"] == "no-store"
    assert set(response.json()) == {"token", "secret"}
    token = response.json()["token"]
    secret = response.json()["secret"]
    assert set(token) == TOKEN_FIELDS
    assert token["expires_at"] is None
    assert token["scopes"] == ["kb:read"]
    assert token["last_used_at"] is None
    stored_tokens = await client.get(path)
    assert stored_tokens.json() == [token]
    assert secret not in stored_tokens.text
    assert await links.verify_token(another_link["public_id"], secret) is None
    ctx = await links.verify_token(link["public_id"], secret)
    assert ctx and ctx.tenant_id == tenant and ctx.scopes == {"kb:read"}
    latest = (await client.get(path)).json()
    assert latest[0]["last_used_at"] is not None
    assert (await client.get(f"/api/links/{link['id']}")).json()["status"] == "active"
    wrong_link = await client.delete(f"/api/links/{another_link['id']}/tokens/{token['id']}")
    assert wrong_link.status_code == 404
    assert (await client.delete(f"{path}/{token['id']}")).status_code == 204
    assert (await client.delete(f"{path}/{token['id']}")).status_code == 204
    assert (await client.get(path)).json()[0]["revoked_at"] is not None
    assert await links.verify_token(link["public_id"], secret) is None
    for body in [{"scopes": ["kb:write"]}, {"ttl_days": 0}, {"scopes": ["unknown"]}]:
        assert (await client.post(path, json={"name": "Invalid", **body})).status_code == 400


async def test_link_validation_and_isolation(client, other_tenant, make_link):
    foreign = await make_link(tenant_id=other_tenant)
    owned = await make_link()
    token, secret = await links.mint_token(other_tenant, foreign["id"], name="Other tenant")
    foreign_path = f"/api/links/{foreign['id']}"
    assert [row["id"] for row in (await client.get("/api/links")).json()] == [str(owned["id"])]
    for method, suffix, kwargs in [
        ("GET", "", {}),
        ("PATCH", "", {"json": {"label": "Altered"}}),
        ("DELETE", "", {}),
        ("GET", "/tokens", {}),
        ("POST", "/tokens", {"json": {"name": "Cross tenant"}}),
        ("DELETE", f"/tokens/{token['id']}", {}),
        ("GET", "/setup", {}),
        ("POST", "/verify", {}),
    ]:
        result = await client.request(method, foreign_path + suffix, **kwargs)
        assert result.status_code == 404, result.text
    assert (await client.delete(f"/api/links/{owned['id']}/tokens/{token['id']}")).status_code == 404
    assert (await links.get_link(other_tenant, foreign["id"]))["label"] == foreign["label"]
    assert await links.verify_token(foreign["public_id"], secret) is not None
    assert (await client.get("/api/links/invalid")).status_code == 422
    assert (await client.get(f"/api/links/{uuid4()}")).status_code == 404
    for bad in [{"label": " "}, {"scopes": ["invalid"]}]:
        assert (await client.post("/api/links", json={"kind": "custom", "label": "Link", **bad})).status_code == 400
    assert (await client.post("/api/links", json={"kind": "invalid", "label": "Link"})).status_code == 422
    bad_wake = {"wake": {"url": "https://169.254.169.254/wake", "key": "fake"}}
    created = await client.post("/api/links", json={"kind": "grok", "label": "Invalid wake", **bad_wake})
    patched = await client.patch(f"/api/links/{owned['id']}", json=bad_wake)
    for response in (created, patched):
        assert response.status_code == 400 and response.json()["error"]["code"] == "unsafe_url"
    assert (await client.get(f"/api/links/{owned['id']}")).json()["wake"] is None


@pytest.mark.parametrize(
    ("kind", "phrase"),
    [
        ("claude", "handoff_inbox"),
        ("chatgpt", "Add custom MCP server"),
        ("grok", "Send the setup message in the same Bot chat"),
        ("muse", "handoff_inbox"),
        ("hermes", "mcp_servers"),
        ("openclaw", "openclaw mcp add"),
        ("bridge", "local harness"),
        ("custom", "Streamable HTTP"),
    ],
)
async def test_setup_per_kind(client, make_link, tenant, kind, phrase):
    link = await make_link(kind=kind)
    _, secret = await links.mint_token(tenant, link["id"], name="Keep private")
    response = await client.get(f"/api/links/{link['id']}/setup")
    assert response.status_code == 200, response.text
    setup = response.json()
    assert set(setup) == {"mcp_url", "instructions_text", "snippets"}
    assert setup["mcp_url"].endswith(f"/mcp/l/{link['public_id']}")
    assert phrase in setup["instructions_text"]
    assert "demarly_whoami" in setup["instructions_text"]
    assert secret not in response.text
    claude, generic, curl = setup["snippets"]
    assert "claude mcp add --transport http" in claude["code"]
    config = json.loads(generic["code"])
    assert config["mcpServers"]["demarly"]["headers"]["Authorization"] == "Bearer <TOKEN>"
    assert "curl " in curl["code"] and "initialize" in curl["code"]
    assert all("<TOKEN>" in snippet["code"] and setup["mcp_url"] in snippet["code"] for snippet in setup["snippets"])


async def test_verify_submits_once_to_local_http_server(client, make_link, tenant):
    link = await make_link(kind="grok")
    path = f"/api/links/{link['id']}"
    response = await client.post(f"{path}/verify")
    assert response.status_code == 200
    assert set(response.json()) == {"wake", "started_at"}
    assert response.json()["wake"] == "none"
    token, plaintext = await links.mint_token(tenant, link["id"], name="MCP")
    received = asyncio.Queue()
    key = "local-fixture-key"
    status = 200

    async def handle(reader, writer):
        try:
            request, *headers = (await reader.readuntil(b"\r\n\r\n")).decode("ascii").strip().split("\r\n")
            values = {name.lower(): value for name, value in (header.split(": ", 1) for header in headers)}
            raw = await reader.readexactly(int(values["content-length"]))
            await received.put((request, values["authorization"], json.loads(raw)))
            writer.write(
                (
                    f"HTTP/1.1 {status} Result\r\n"
                    "Location: /should-not-follow\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                ).encode("ascii")
            )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    async with server:
        port = server.sockets[0].getsockname()[1]
        wake = await client.patch(path, json={"wake": {"url": f"http://127.0.0.1:{port}/wake", "key": key}})
        assert wake.status_code == 200, wake.text
        for status, expected in [(200, "sent"), (202, "failed"), (302, "failed"), (401, "failed")]:
            result = await client.post(f"{path}/verify")
            assert result.status_code == 200, result.text
            assert result.json()["wake"] == expected
            assert result.json().get("detail") == (None if status == 200 else f"Wake returned HTTP {status}.")
            assert key not in result.text
            request, authorization, payload = await asyncio.wait_for(received.get(), 3)
            assert request == "POST /wake HTTP/1.1"
            assert authorization == f"Bearer {key}"
            assert payload == {
                "schema": "demarly.wake.v1",
                "kind": "verify",
                "link": link["public_id"],
                "agent": "",
                "handoff": None,
                "correlation": str(UUID(payload["correlation"])),
            }
            assert received.empty()
    assert (await client.get(path)).json()["last_seen_at"] is None
    assert (await links.verify_token(link["public_id"], plaintext)).token_id == token["id"]
    seen = datetime.fromisoformat((await client.get(path)).json()["last_seen_at"])
    assert seen > datetime.fromisoformat(result.json()["started_at"])
    unreachable = await client.post(f"{path}/verify")
    assert unreachable.json()["wake"] == "failed"
    assert key not in unreachable.text
