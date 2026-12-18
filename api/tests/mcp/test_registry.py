"""MCP tool registry: registration rules, scope-filtered listing, validated calls."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import BaseModel, Field

from demarly.mcp import registry
from demarly.mcp.registry import McpContext, McpToolError, mcp_tool
from demarly.testing import isolated_registries, make_mcp_context


class SearchArgs(BaseModel):
    query: str = Field(min_length=1)
    limit: int = Field(default=8, ge=1, le=50)


@pytest.fixture(autouse=True)
def _isolated():
    with isolated_registries():
        yield


def _register_samples():
    @mcp_tool(name="t_search", scope="kb:read", description="Search   the\n knowledge base.", read_only=True)
    async def t_search(ctx: McpContext, args: SearchArgs) -> dict:
        return {
            "tenant": ctx.tenant_id,
            "link": ctx.link_id,
            "query": args.query,
            "limit": args.limit,
            "at": datetime(2026, 1, 2, tzinfo=UTC),
        }

    @mcp_tool(name="t_write", scope="kb:write", description="Propose an edit.")
    async def t_write(ctx: McpContext, args: SearchArgs) -> dict:
        return {"ok": True}

    @mcp_tool(name="t_whoami", scope=None, description="Who am I.", title="Who am I")
    async def t_whoami(ctx: McpContext) -> dict:
        return {"link": ctx.link.public_id, "scopes": sorted(ctx.link.scopes)}

    return t_search, t_write, t_whoami


def test_decorator_returns_the_function_and_records_a_spec():
    t_search, _, t_whoami = _register_samples()
    spec = registry.get_tool("t_search")
    assert spec.handler is t_search and spec.args_model is SearchArgs and spec.scope == "kb:read"
    assert spec.description == "Search the knowledge base."
    descriptor = spec.descriptor()
    assert descriptor["name"] == "t_search"
    assert descriptor["inputSchema"]["required"] == ["query"]
    assert descriptor["inputSchema"]["properties"]["limit"]["default"] == 8
    assert descriptor["annotations"] == {"readOnlyHint": True}
    whoami = registry.get_tool("t_whoami").descriptor()
    assert whoami["inputSchema"] == {"type": "object", "properties": {}, "additionalProperties": False}
    assert whoami["title"] == "Who am I" and "annotations" not in whoami
    assert t_whoami.__name__ == "t_whoami"


def test_list_tools_filters_by_scope():
    _register_samples()
    ours = {"t_search", "t_write", "t_whoami"}

    def visible(scopes):
        return [t.name for t in registry.list_tools(scopes) if t.name in ours]

    assert visible([]) == ["t_whoami"]
    assert visible(["kb:read"]) == ["t_search", "t_whoami"]
    assert visible({"kb:read", "kb:write", "handoffs:work"}) == ["t_search", "t_whoami", "t_write"]
    assert visible(["connectors:read"]) == ["t_whoami"]


async def test_handlers_can_be_called_directly(tenant):
    t_search, _, _ = _register_samples()
    ctx = make_mcp_context(tenant, scopes=["kb:read"])
    result = await t_search(ctx, SearchArgs(query="pricing"))
    assert result["tenant"] == tenant and result["limit"] == 8


async def test_call_tool_validates_and_returns_json_ready_data():
    _register_samples()
    tenant_id, link_id = uuid4(), uuid4()
    ctx = make_mcp_context(tenant_id, link_id=link_id, scopes=["kb:read"])
    result = await registry.call_tool(ctx, "t_search", {"query": "refunds", "limit": "3"})
    assert result == {
        "tenant": str(tenant_id),
        "link": str(link_id),
        "query": "refunds",
        "limit": 3,
        "at": "2026-01-02T00:00:00Z",
    }
    assert await registry.call_tool(ctx, "t_whoami") == {"link": "lnk_test", "scopes": ["kb:read"]}
    assert await registry.call_tool(ctx, "t_whoami", {"ignored": 1}) == {"link": "lnk_test", "scopes": ["kb:read"]}


async def test_call_tool_errors():
    _register_samples()
    ctx = make_mcp_context(uuid4(), scopes=["kb:read"])

    with pytest.raises(McpToolError) as unknown:
        await registry.call_tool(ctx, "nope", {})
    assert unknown.value.code == "unknown_tool"

    with pytest.raises(McpToolError) as forbidden:
        await registry.call_tool(ctx, "t_write", {"query": "x"})
    assert forbidden.value.code == "forbidden" and forbidden.value.data == {"scope": "kb:write"}

    with pytest.raises(McpToolError) as invalid:
        await registry.call_tool(ctx, "t_search", {"limit": 500})
    assert invalid.value.code == "invalid_arguments"
    fields = {issue["field"] for issue in invalid.value.data["issues"]}
    assert fields == {"query", "limit"}
    assert invalid.value.to_dict()["code"] == "invalid_arguments"

    with pytest.raises(McpToolError):
        await registry.call_tool(ctx, "t_search", None)


async def test_handler_errors_propagate():
    @mcp_tool(name="t_boom", scope="kb:read", description="Fails.")
    async def t_boom(ctx: McpContext) -> dict:
        raise McpToolError("not_found", "No such page.", data={"page": "x"})

    @mcp_tool(name="t_crash", scope="kb:read", description="Crashes.")
    async def t_crash(ctx: McpContext) -> dict:
        raise RuntimeError("bug")

    ctx = make_mcp_context(uuid4(), scopes=["kb:read"])
    with pytest.raises(McpToolError) as raised:
        await registry.call_tool(ctx, "t_boom")
    assert raised.value.to_dict() == {"code": "not_found", "message": "No such page.", "data": {"page": "x"}}
    with pytest.raises(RuntimeError):
        await registry.call_tool(ctx, "t_crash")


def test_registration_fails_loudly_on_mistakes():
    _register_samples()

    with pytest.raises(ValueError, match="unknown scope"):

        @mcp_tool(name="t_typo", scope="kb:reed", description="x")
        async def t_typo(ctx: McpContext) -> dict: ...

    with pytest.raises(ValueError, match="invalid MCP tool name"):

        @mcp_tool(name="Bad-Name", scope=None, description="x")
        async def bad_name(ctx: McpContext) -> dict: ...

    with pytest.raises(ValueError, match="already registered"):

        @mcp_tool(name="t_search", scope="kb:read", description="x")
        async def another_search(ctx: McpContext) -> dict: ...

    with pytest.raises(TypeError, match="async"):

        @mcp_tool(name="t_sync", scope=None, description="x")
        def t_sync(ctx: McpContext) -> dict: ...

    with pytest.raises(TypeError, match="pydantic model"):

        @mcp_tool(name="t_untyped", scope=None, description="x")
        async def t_untyped(ctx: McpContext, args: dict) -> dict: ...

    assert registry.get_tool("t_typo") is None and registry.get_tool("t_untyped") is None


def test_isolated_registries_restores():
    before = {t.name for t in registry.all_tools()}
    with isolated_registries():
        _register_samples()
        registry.unregister_tool("t_write")
        assert registry.get_tool("t_search") is not None
    assert {t.name for t in registry.all_tools()} == before
