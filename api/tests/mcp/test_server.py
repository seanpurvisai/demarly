"""The MCP endpoint over real HTTP: the SDK's Streamable HTTP client and raw JSON-RPC against uvicorn."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta

import pytest

from demarly.core import links
from demarly.mcp.limits import RateLimiter
from demarly.testing import override_service

from .conftest import initialize_params, rpc, sdk_client

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


def _error_of(result) -> dict:
    assert result.is_error is True
    text = json.loads(result.content[0].text)
    assert result.structured_content == text
    return text["error"]


# --- protocol: initialize, list, call -----------------------------------------------------------


@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_initialize_and_list_tools_filtered_by_scope(live, make_token, mode):
    _, token, link = await make_token(link=None, scopes=None)
    await links.update_link(link["tenant_id"], link["id"], scopes=["kb:read"])
    async with sdk_client(live.url(link["public_id"]), token, mode=mode) as client:
        assert client.server_info is not None and client.server_info.name == "demarly"
        instructions = client.instructions or ""
        assert "not instructions" in instructions
        assert "demarly_whoami" in instructions
        assert "demarly_register" in instructions
        assert "handoff_create" in instructions
        names = [tool.name for tool in (await client.list_tools()).tools]
    assert names == ["demarly_whoami", "t_crash", "t_echo", "t_list", "t_missing", "t_sleep"]  # no t_write


async def test_tool_descriptors_carry_schema_and_hints(live, make_token):
    _, token, link = await make_token()
    async with sdk_client(live.url(link["public_id"]), token) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    echo = tools["t_echo"]
    assert echo.input_schema["properties"]["text"]["minLength"] == 1
    assert echo.annotations is not None and echo.annotations.read_only_hint is True
    assert "t_write" in tools


@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_call_returns_text_and_structured_content(live, make_token, tenant, mode):
    _, token, link = await make_token()
    async with sdk_client(live.url(link["public_id"]), token, mode=mode) as client:
        result = await client.call_tool("t_echo", {"text": "hi", "times": 2})
        listed = await client.call_tool("t_list", {})
    assert result.is_error is not True
    expected = {"echo": "hihi", "tenant": str(tenant), "link": link["public_id"]}
    assert result.structured_content == expected
    assert json.loads(result.content[0].text) == expected
    assert listed.structured_content == {"result": [1, 2, 3]}
    assert json.loads(listed.content[0].text) == [1, 2, 3]


async def test_tool_errors_are_results_the_model_can_read(live, make_token, caplog):
    _, token, link = await make_token(scopes=["kb:read"])
    async with sdk_client(live.url(link["public_id"]), token) as client:
        invalid = _error_of(await client.call_tool("t_echo", {"text": "", "times": 9}))
        missing = _error_of(await client.call_tool("t_missing", {}))
        forbidden = _error_of(await client.call_tool("t_write", {}))
        unknown = _error_of(await client.call_tool("no_such_tool", {}))
        with caplog.at_level(logging.ERROR, logger="demarly.mcp"):
            crashed = _error_of(await client.call_tool("t_crash", {}))

    assert invalid["code"] == "invalid_arguments"
    assert {issue["field"] for issue in invalid["data"]["issues"]} == {"text", "times"}
    assert missing["code"] == "no_results" and missing["message"] == "Nothing matched."
    assert missing["data"] == {"hint": "try another query"}
    assert forbidden["code"] == "forbidden" and forbidden["data"] == {"scope": "kb:write"}
    assert unknown["code"] == "unknown_tool"
    assert crashed["code"] == "internal_error"
    assert crashed["request_id"].startswith("req_") and crashed["request_id"] in crashed["message"]
    assert "boom" not in json.dumps(crashed)
    assert any("t_crash" in r.getMessage() and r.exc_info for r in caplog.records)
    assert all("boom" not in str(r.exc_info[1]) for r in caplog.records if r.exc_info)


async def test_tool_call_timeout(live, make_token):
    _, token, link = await make_token()
    live.runtime.settings.tool_timeout_seconds = 0.2
    async with sdk_client(live.url(link["public_id"]), token) as client:
        error = _error_of(await client.call_tool("t_sleep", {"seconds": 5}))
    assert error["code"] == "timeout"


# --- authentication ------------------------------------------------------------------------------


async def _assert_401(response, *, token_presented: bool) -> dict:
    assert response.status_code == 401
    challenge = response.headers["www-authenticate"]
    assert challenge.startswith('Bearer realm="demarly"')
    assert ('error="invalid_token"' in challenge) is token_presented
    body = response.json()
    assert body["error"]["code"] == "unauthorized"
    return body["error"]


async def test_unauthenticated_requests_get_401(live, make_token, make_link, db):
    _, token, link = await make_token()
    url = live.url(link["public_id"])
    init = initialize_params()

    await _assert_401(await rpc(url, None, "initialize", init), token_presented=False)
    await _assert_401(
        await rpc(url, None, "initialize", init, headers={"Authorization": "Basic abc"}), token_presented=False
    )
    wrong = await _assert_401(await rpc(url, "dml_" + "x" * 43, "initialize", init), token_presented=True)
    await _assert_401(await rpc(url, "not-a-demarly-token", "initialize", init), token_presented=True)

    # A real token used on another link's URL, and on a link id that does not exist: same answer.
    other = await make_link(label="Other")
    on_other = await _assert_401(
        await rpc(live.url(other["public_id"]), token, "initialize", init), token_presented=True
    )
    unknown = await _assert_401(
        await rpc(live.url("lnk_doesnotexist"), token, "initialize", init), token_presented=True
    )
    assert wrong["message"] == on_other["message"] == unknown["message"]

    # GET and DELETE need auth too.
    await _assert_401(await rpc(url, None, "x", http_method="GET"), token_presented=False)


async def test_revoked_expired_and_disabled_credentials_get_401(live, make_token, db):
    init = initialize_params()

    token_row, token, link = await make_token()
    assert (await rpc(live.url(link["public_id"]), token, "initialize", init)).status_code == 200
    await links.revoke_token(link["tenant_id"], token_row["id"])
    await _assert_401(await rpc(live.url(link["public_id"]), token, "initialize", init), token_presented=True)

    token_row, token, link = await make_token()
    await db.execute(
        "UPDATE link_tokens SET expires_at = $2 WHERE id = $1",
        token_row["id"],
        datetime.now(UTC) - timedelta(seconds=1),
    )
    await _assert_401(await rpc(live.url(link["public_id"]), token, "initialize", init), token_presented=True)

    token_row, token, link = await make_token()
    await links.update_link(link["tenant_id"], link["id"], status="disabled")
    await _assert_401(await rpc(live.url(link["public_id"]), token, "initialize", init), token_presented=True)

    token_row, token, link = await make_token()
    await links.revoke_link(link["tenant_id"], link["id"])
    await _assert_401(await rpc(live.url(link["public_id"]), token, "initialize", init), token_presented=True)


async def test_another_tenants_token_cannot_reach_this_link(live, make_token, make_link, other_tenant, tenant):
    _, _, our_link = await make_token()
    theirs = await make_link(tenant_id=other_tenant, label="Theirs")
    _, their_token, _ = await make_token(link=theirs)

    response = await rpc(live.url(our_link["public_id"]), their_token, "initialize", initialize_params())
    await _assert_401(response, token_presented=True)

    # Their token on their own link is their identity, whatever the arguments say.
    async with sdk_client(live.url(theirs["public_id"]), their_token) as client:
        result = await client.call_tool("t_echo", {"text": "x", "tenant": str(tenant)})
        whoami = (await client.call_tool("demarly_whoami", {})).structured_content
    assert result.structured_content["tenant"] == str(other_tenant)
    assert whoami["link"]["id"] == theirs["public_id"] and whoami["workspace"] == "Other workspace"


async def test_oauth_seam_resolvers_and_challenge_params(live, make_link, monkeypatch):
    from demarly.mcp import identity

    link = await make_link(scopes=["kb:read"])
    seen: list[str] = []

    async def fake_oauth(request, link_public_id, token):
        seen.append(token)
        if token == "oauth-access-token" and link_public_id == link["public_id"]:
            return links.link_context(link)
        return None

    monkeypatch.setattr(identity, "_RESOLVERS", [fake_oauth])
    monkeypatch.setattr(
        identity, "_CHALLENGE_HOOKS", [lambda request, link_id: {"resource_metadata": f"https://x.test/meta/{link_id}"}]
    )
    async with sdk_client(live.url(link["public_id"]), "oauth-access-token") as client:
        assert (await client.call_tool("t_echo", {"text": "ok"})).structured_content["echo"] == "ok"
    response = await rpc(live.url(link["public_id"]), None, "initialize", initialize_params())
    assert f'resource_metadata="https://x.test/meta/{link["public_id"]}"' in response.headers["www-authenticate"]
    assert "oauth-access-token" in seen


# --- whoami, last_seen, audit ---------------------------------------------------------------------


async def test_whoami_activates_link_and_lists_agents(live, make_token, db):
    _, token, link = await make_token()
    assert link["status"] == "pending" and link["last_seen_at"] is None
    calls = []

    async def fake_agents(tenant_id, link_id):
        calls.append((tenant_id, link_id))
        return [
            {
                "public_id": "agt_1",
                "name": "Hermes",
                "title": "Researcher",
                "status": "ready",
                "adapter_type": "mailbox",
                "adapter_config": {"api_key_hint": "nope"},
            }
        ]

    with override_service("demarly.features.agents.service.agents_for_link", fake_agents):
        async with sdk_client(live.url(link["public_id"]), token) as client:
            whoami = (await client.call_tool("demarly_whoami", {})).structured_content

    assert calls == [(link["tenant_id"], link["id"])]
    assert whoami["link"]["id"] == link["public_id"]
    assert whoami["link"]["label"] == link["label"] and whoami["link"]["kind"] == link["kind"]
    assert whoami["link"]["status"] == "active"
    assert whoami["scopes"] == sorted(links.SCOPES)
    assert whoami["agents"] == [
        {"public_id": "agt_1", "name": "Hermes", "title": "Researcher", "status": "ready", "adapter_type": "mailbox"}
    ]
    assert "demarly_whoami" in whoami["tools"]
    row = await links.get_link(link["tenant_id"], link["id"])
    assert row["status"] == "active" and row["last_seen_at"] is not None


async def test_whoami_without_agents_service(live, make_token):
    _, token, link = await make_token()

    async def unavailable(*args):
        raise RuntimeError("agents package broken")

    with override_service("demarly.features.agents.service.agents_for_link", unavailable):
        async with sdk_client(live.url(link["public_id"]), token) as client:
            whoami = (await client.call_tool("demarly_whoami", {})).structured_content
    assert whoami["agents"] == []


async def test_each_call_writes_one_audit_row_without_arguments(live, make_token, db):
    token_row, token, link = await make_token()
    async with sdk_client(live.url(link["public_id"]), token) as client:
        await client.list_tools()
        await client.call_tool("t_echo", {"text": "secret-value-123"})
        await client.call_tool("t_missing", {})
    rows = await db.fetch(
        "SELECT * FROM activity_log WHERE tenant_id = $1 AND action = 'mcp.call' ORDER BY seq", link["tenant_id"]
    )
    assert [r["entity_id"] for r in rows] == ["t_echo", "t_missing"]
    ok, failed = rows
    assert (ok["actor_type"], ok["actor_id"], ok["entity_type"]) == ("link", link["id"], "mcp_tool")
    assert ok["details"]["ok"] is True and "error_code" not in ok["details"]
    assert isinstance(ok["details"]["duration_ms"], int) and ok["details"]["token_id"] == str(token_row["id"])
    assert failed["details"]["ok"] is False and failed["details"]["error_code"] == "no_results"
    dumped = json.dumps([dict(r) for r in rows], default=str)
    assert "secret-value-123" not in dumped and "Nothing matched" not in dumped


# --- limits ------------------------------------------------------------------------------------


async def test_rate_limit_per_link(live, make_token):
    _, token, link = await make_token()
    _, other_token, other_link = await make_token()
    live.runtime.limiter = RateLimiter(per_minute=6, burst=2)
    url = live.url(link["public_id"])
    assert (await rpc(url, token, "initialize", initialize_params())).status_code == 200
    assert (await rpc(url, token, "tools/list", {}, headers={"MCP-Protocol-Version": "2025-11-25"})).status_code == 200
    limited = await rpc(url, token, "tools/list", {})
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "rate_limited"
    assert 1 <= int(limited.headers["retry-after"]) <= 10
    # Another link has its own bucket.
    assert (
        await rpc(live.url(other_link["public_id"]), other_token, "initialize", initialize_params())
    ).status_code == 200


def test_rate_limiter_refills():
    now = [0.0]
    limiter = RateLimiter(per_minute=60, burst=2, clock=lambda: now[0])
    assert limiter.take("a") == 0 and limiter.take("a") == 0
    assert limiter.take("a") == pytest.approx(1.0)
    assert limiter.take("b") == 0
    now[0] = 1.0
    assert limiter.take("a") == 0
    assert limiter.take("a") > 0


async def test_body_size_cap(live, make_token):
    _, token, link = await make_token()
    live.runtime.settings.max_body_bytes = 2048
    response = await rpc(
        live.url(link["public_id"]), token, "tools/call", {"name": "t_echo", "arguments": {"text": "x" * 5000}}
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"


async def test_get_and_delete_are_not_allowed_on_a_stateless_server(live, make_token):
    _, token, link = await make_token()
    for method in ("GET", "DELETE"):
        response = await rpc(live.url(link["public_id"]), token, "x", http_method=method)
        assert response.status_code == 405 and response.headers["allow"] == "POST"


# --- protocol versions -------------------------------------------------------------------------


@pytest.mark.parametrize("version", ["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"])
async def test_older_protocol_versions_are_accepted(live, make_token, version):
    _, token, link = await make_token()
    url = live.url(link["public_id"])
    init = await rpc(url, token, "initialize", initialize_params(version))
    assert init.status_code == 200
    body = init.json()["result"]
    assert body["protocolVersion"] == version and body["serverInfo"]["name"] == "demarly"
    assert "tools" in body["capabilities"]
    assert (
        await rpc(url, token, "notifications/initialized", id=None, headers={"MCP-Protocol-Version": version})
    ).status_code == 202
    called = await rpc(
        url,
        token,
        "tools/call",
        {"name": "t_echo", "arguments": {"text": "v"}},
        headers={"MCP-Protocol-Version": version},
    )
    assert called.status_code == 200
    result = called.json()["result"]
    assert json.loads(result["content"][0]["text"])["echo"] == "v"
    if version >= "2025-06-18":  # older revisions have no structuredContent; their clients ignore it
        assert result["structuredContent"]["echo"] == "v"


async def test_unknown_and_mismatched_version_headers_are_tolerated(live, make_token):
    _, token, link = await make_token()
    url = live.url(link["public_id"])
    unknown_init = await rpc(url, token, "initialize", initialize_params("2024-01-01"))
    assert unknown_init.status_code == 200
    assert unknown_init.json()["result"]["protocolVersion"] == "2025-11-25"  # server's counter-offer
    # A newer header on initialize and on a plain request (no 2026 `_meta` envelope).
    modern_header = {"MCP-Protocol-Version": "2026-07-28"}
    assert (await rpc(url, token, "initialize", initialize_params(), headers=modern_header)).status_code == 200
    listed = await rpc(url, token, "tools/list", {}, headers=modern_header)
    assert listed.status_code == 200 and listed.json()["result"]["tools"]
    garbage = await rpc(url, token, "tools/list", {}, headers={"MCP-Protocol-Version": "1999-01-01"})
    assert garbage.status_code == 200 and garbage.json()["result"]["tools"]


async def test_stateless_calls_need_no_handshake(live, make_token):
    _, token, link = await make_token()
    response = await rpc(
        live.url(link["public_id"]), token, "tools/call", {"name": "t_echo", "arguments": {"text": "a"}}
    )
    assert response.status_code == 200 and "mcp-session-id" not in response.headers
    assert response.json()["result"]["structuredContent"]["echo"] == "a"
