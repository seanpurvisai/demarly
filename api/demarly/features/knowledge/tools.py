from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, model_validator
from pydantic_core import to_jsonable_python

from demarly.core.links import LinkContext
from demarly.errors import ApiError
from demarly.mcp.registry import McpContext, McpToolError, ToolSpec, mcp_tool

from . import agent, journal, proposals
from .schemas import Markdown, QueryText, Title

Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000, pattern=r"^[^\x00]*$")]


class KbSearchArgs(BaseModel):
    query: QueryText
    limit: int = Field(default=8, ge=1, le=20)


class KbReadArgs(BaseModel):
    page: Reference | None = None
    citation: Reference | None = None
    offset: int = Field(default=0, ge=0, description="Markdown character offset from next_offset.")
    record_offset: int | None = Field(default=None, ge=0, le=2_147_483_647)


class KbListArgs(BaseModel):
    parent: Reference | None = Field(default=None, description="Parent page id or slug. Omit for the whole tree.")
    offset: int = Field(default=0, ge=0, le=2_147_483_647)


class KbGrepArgs(BaseModel):
    pattern: Annotated[str, StringConstraints(min_length=1, max_length=300, pattern=r"^[^\x00]*$")]
    regex: bool = False
    context: int = Field(default=2, ge=0, le=3)
    limit: int = Field(default=12, ge=1, le=20)
    page: Reference | None = None


class KbProposeEditArgs(BaseModel):
    page: Reference | None = None
    title: Title | None = None
    body_md: Markdown
    summary: Note
    base_hash: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def validate_target(self):
        if self.page is not None and self.base_hash is None:
            raise ValueError("Editing a page requires the content_hash returned by kb_read as base_hash.")
        if self.page is None and (self.title is None or self.base_hash is not None):
            raise ValueError("Creating a page requires a title and an empty base_hash.")
        return self


class KbAppendLogArgs(BaseModel):
    note: Note


async def _discover_tools(link: LinkContext, candidates: list[ToolSpec]) -> set[str]:
    grant = await agent.get_grant(link)
    return {tool.name for tool in candidates if agent.grant_allows(grant, tool.name, write=tool.scope == "kb:write")}


@asynccontextmanager
async def _access(ctx: McpContext, tool: str, *, write: bool = False) -> AsyncIterator[None]:
    try:
        await agent.check_access(ctx.link, tool, write=write)
        yield
    except ApiError as exc:
        raise McpToolError(exc.code, exc.message, data=exc.details) from exc


@mcp_tool(
    name="kb_search",
    scope="kb:read",
    discovery_filter=_discover_tools,
    read_only=True,
    description="Find relevant paragraphs in the shared knowledge base. Returns snippets and citation ids to cite.",
)
async def kb_search(ctx: McpContext, args: KbSearchArgs) -> dict:
    async with _access(ctx, "kb_search"):
        result = await agent.search(ctx.tenant_id, args.query, args.limit)
        for hit in result["hits"]:
            if len(hit["text"]) > 900:
                hit["text"] = f"{hit['text'][:899]}…"
        return result


@mcp_tool(
    name="kb_read",
    scope="kb:read",
    discovery_filter=_discover_tools,
    read_only=True,
    description="Read page Markdown, its revision hash and cited records by page id, slug, or citation id. "
    "Use next_offset and next_record_offset to continue long results.",
)
async def kb_read(ctx: McpContext, args: KbReadArgs) -> dict:
    async with _access(ctx, "kb_read"):
        return to_jsonable_python(await agent.read(ctx.tenant_id, **args.model_dump()))


@mcp_tool(
    name="kb_list",
    scope="kb:read",
    discovery_filter=_discover_tools,
    read_only=True,
    description="Browse the page tree or a parent's immediate children. Returns titles, ids, slugs and citation ids.",
)
async def kb_list(ctx: McpContext, args: KbListArgs) -> dict:
    async with _access(ctx, "kb_list"):
        return to_jsonable_python(await agent.list_pages(ctx.tenant_id, args.parent, args.offset))


@mcp_tool(
    name="kb_grep",
    scope="kb:read",
    discovery_filter=_discover_tools,
    read_only=True,
    description="Find literal text or a regular expression in Markdown lines. Returns line context and citation ids.",
)
async def kb_grep(ctx: McpContext, args: KbGrepArgs) -> dict:
    async with _access(ctx, "kb_grep"):
        return to_jsonable_python(await agent.grep(ctx.tenant_id, **args.model_dump()))


@mcp_tool(
    name="kb_propose_edit",
    scope="kb:write",
    discovery_filter=_discover_tools,
    read_only=False,
    description="Submit Markdown for user review. To edit, pass the page id or slug and the base_hash from kb_read. "
    "To create a page, pass its title and omit page and base_hash.",
)
async def kb_propose_edit(ctx: McpContext, args: KbProposeEditArgs) -> dict:
    async with _access(ctx, "kb_propose_edit", write=True):
        result = await proposals.create(ctx.tenant_id, ctx.link_id, **args.model_dump())
        return to_jsonable_python({key: result[key] for key in ("id", "page_id", "title", "status")})


@mcp_tool(
    name="kb_append_log",
    scope="kb:write",
    discovery_filter=_discover_tools,
    read_only=False,
    description="Append a note to the knowledge change log. Returns the new log entry id.",
)
async def kb_append_log(ctx: McpContext, args: KbAppendLogArgs) -> dict:
    async with _access(ctx, "kb_append_log", write=True):
        entry = await journal.append(
            ctx.tenant_id,
            "note.appended",
            actor_type="link",
            actor_id=ctx.link_id,
            note=args.note,
        )
        return {"id": str(entry["id"])}
