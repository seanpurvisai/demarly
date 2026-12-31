"""Registry of MCP tools. Features register tools here; the transport (`demarly.mcp.server`) lists
and calls them.

    class KbSearchArgs(BaseModel):
        query: str
        limit: int = 8

    @mcp_tool(name="kb_search", scope="kb:read",
              description="Search the shared knowledge base. Returns records with citation ids.")
    async def kb_search(ctx: McpContext, args: KbSearchArgs) -> dict: ...

A handler takes the context and, optionally, one pydantic model of arguments. It returns
JSON-serialisable data or raises `McpToolError(code, message)`. The decorator returns the function
unchanged, so tests call it directly: `await kb_search(ctx, KbSearchArgs(query="x"))`.

The tenant and link come from `ctx.link` (a verified credential). Never accept a tenant, link or
agent identity from tool arguments.
"""

from __future__ import annotations

import inspect
import re
import typing
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ValidationError
from pydantic_core import to_jsonable_python

from demarly.core.links import SCOPES, LinkContext
from demarly.ids import new_request_id

ToolHandler = Callable[..., Awaitable[Any]]

_TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_EMPTY_SCHEMA: dict[str, Any] = {"type": "object", "properties": {}, "additionalProperties": False}


@dataclass(frozen=True)
class McpContext:
    link: LinkContext
    request_id: str = field(default_factory=new_request_id)

    @property
    def tenant_id(self) -> UUID:
        return self.link.tenant_id

    @property
    def link_id(self) -> UUID:
        return self.link.link_id


class McpToolError(Exception):
    """An error the calling agent should see. `code` is a stable snake_case word."""

    def __init__(self, code: str, message: str, *, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data

    def to_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.data is not None:
            body["data"] = to_jsonable_python(self.data, fallback=str)
        return body


@dataclass(frozen=True)
class ToolSpec:
    name: str
    scope: str | None  # None = available to every authenticated link (e.g. demarly_whoami)
    description: str
    handler: ToolHandler
    args_model: type[BaseModel] | None
    input_schema: dict[str, Any]
    title: str | None = None
    read_only: bool | None = None  # hint for clients; None = not stated
    discovery_filter: DiscoveryFilter | None = None

    def descriptor(self) -> dict[str, Any]:
        """The shape MCP `tools/list` wants."""
        out: dict[str, Any] = {"name": self.name, "description": self.description, "inputSchema": self.input_schema}
        if self.title:
            out["title"] = self.title
        if self.read_only is not None:
            out["annotations"] = {"readOnlyHint": self.read_only}
        return out


DiscoveryFilter = Callable[[LinkContext, list[ToolSpec]], Awaitable[set[str]]]

_TOOLS: dict[str, ToolSpec] = {}


def _args_model_of(handler: ToolHandler) -> type[BaseModel] | None:
    params = list(inspect.signature(handler).parameters.values())
    if not params or len(params) > 2:
        raise TypeError(f"{handler.__qualname__}: an MCP tool handler takes (ctx) or (ctx, args)")
    if len(params) == 1:
        return None
    hints = typing.get_type_hints(handler)
    model = hints.get(params[1].name)
    if not (isinstance(model, type) and issubclass(model, BaseModel)):
        raise TypeError(f"{handler.__qualname__}: annotate the second parameter with a pydantic model")
    return model


def mcp_tool(
    *,
    name: str,
    scope: str | None,
    description: str,
    title: str | None = None,
    read_only: bool | None = None,
    discovery_filter: DiscoveryFilter | None = None,
) -> Callable[[ToolHandler], ToolHandler]:
    """Register an MCP tool. Raises at import time on a bad name, unknown scope or duplicate."""

    def decorate(handler: ToolHandler) -> ToolHandler:
        if not _TOOL_NAME.match(name):
            raise ValueError(f"invalid MCP tool name: {name!r} (lowercase letters, digits and underscores)")
        if scope is not None and scope not in SCOPES:
            raise ValueError(f"tool {name!r}: unknown scope {scope!r}; expected one of {sorted(SCOPES)}")
        if not inspect.iscoroutinefunction(handler):
            raise TypeError(f"tool {name!r}: the handler must be an async function")
        existing = _TOOLS.get(name)
        if existing is not None and (existing.handler.__module__, existing.handler.__qualname__) != (
            handler.__module__,
            handler.__qualname__,
        ):
            raise ValueError(
                f"MCP tool {name!r} is already registered by "
                f"{existing.handler.__module__}.{existing.handler.__qualname__}"
            )
        model = _args_model_of(handler)
        schema = model.model_json_schema() if model is not None else dict(_EMPTY_SCHEMA)
        _TOOLS[name] = ToolSpec(
            name=name,
            scope=scope,
            description=" ".join(description.split()),
            handler=handler,
            args_model=model,
            input_schema=schema,
            title=title,
            read_only=read_only,
            discovery_filter=discovery_filter,
        )
        return handler

    return decorate


def get_tool(name: str) -> ToolSpec | None:
    return _TOOLS.get(name)


def all_tools() -> list[ToolSpec]:
    return sorted(_TOOLS.values(), key=lambda t: t.name)


def list_tools(scopes: Iterable[str]) -> list[ToolSpec]:
    """Tools that pass the scope check, sorted by name."""
    held = frozenset(scopes)
    return [tool for tool in all_tools() if tool.scope is None or tool.scope in held]


async def discover_tools(link: LinkContext) -> list[ToolSpec]:
    """Apply each feature filter once to its scope-eligible tools."""
    tools = list_tools(link.scopes)
    groups: dict[DiscoveryFilter, list[ToolSpec]] = {}
    for tool in tools:
        if tool.discovery_filter is not None:
            groups.setdefault(tool.discovery_filter, []).append(tool)
    allowed = {filter_tools: await filter_tools(link, candidates) for filter_tools, candidates in groups.items()}
    return [tool for tool in tools if tool.discovery_filter is None or tool.name in allowed[tool.discovery_filter]]


def unregister_tool(name: str) -> None:
    _TOOLS.pop(name, None)


async def call_tool(ctx: McpContext, name: str, arguments: dict[str, Any] | None = None) -> Any:
    """Check the scope, validate the arguments, run the handler and return JSON-ready data.

    Raises `McpToolError` with code `unknown_tool`, `forbidden` or `invalid_arguments`, or whatever
    the handler raises. Other exceptions propagate; the transport turns them into `internal_error`.
    """
    tool = _TOOLS.get(name)
    if tool is None:
        raise McpToolError("unknown_tool", f"There is no tool named {name!r}.")
    if tool.scope is not None and tool.scope not in ctx.link.scopes:
        raise McpToolError(
            "forbidden",
            f"This link does not hold the {tool.scope} scope needed for {name}.",
            data={"scope": tool.scope},
        )
    if tool.args_model is None:
        result = await tool.handler(ctx)
    else:
        try:
            args = tool.args_model.model_validate(arguments or {})
        except ValidationError as exc:
            issues = [
                {"field": ".".join(str(p) for p in err["loc"]), "message": err["msg"]}
                for err in exc.errors(include_url=False, include_input=False)
            ]
            summary = "; ".join(f"{i['field'] or 'arguments'}: {i['message']}" for i in issues[:5])
            raise McpToolError(
                "invalid_arguments", f"Invalid arguments for {name}: {summary}", data={"issues": issues}
            ) from exc
        result = await tool.handler(ctx, args)
    return to_jsonable_python(result, fallback=str)
