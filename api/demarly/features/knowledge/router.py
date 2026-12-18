from collections.abc import AsyncGenerator
from pathlib import PurePosixPath
from typing import Annotated
from urllib.parse import quote, urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import PlainTextResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import ValidationError
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from demarly.auth import Principal, current_principal
from demarly.core import links
from demarly.core.links import LinkContext
from demarly.errors import ApiError, BadRequest, Unauthorized

from . import agent, graph, journal, pages, proposals, service, sources
from .schemas import KnowledgeGraph, PageCreate, PageUpdate, PastedSource, ProposalStatus, QueryText, SearchLimit
from .settings import KnowledgeSettings, get_knowledge_settings

router = APIRouter(prefix="/knowledge", tags=["knowledge"])
root_router = APIRouter(prefix="/kb/l/{link_public_id}", tags=["knowledge agent"])

Owner = Annotated[Principal, Depends(current_principal)]
Bearer = Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))]
SearchQuery = Annotated[QueryText, Query()]
Limit = Annotated[SearchLimit, Query()]
PageRef = Annotated[str | None, Query(min_length=1, max_length=240)]
Offset = Annotated[int, Query(ge=0, le=2_147_483_647)]


@router.get("/tree")
async def tree(owner: Owner):
    return await pages.tree(owner.tenant_id)


@router.get("/graph", response_model=KnowledgeGraph)
async def knowledge_graph(owner: Owner):
    return await graph.read_graph(owner.tenant_id)


@router.post("/pages", status_code=201)
async def create_page(body: PageCreate, owner: Owner):
    return await service.create_page(owner.tenant_id, owner.user_id, body)


@router.get("/pages/{page_id}")
async def get_page(page_id: UUID, owner: Owner):
    return await pages.get(owner.tenant_id, page_id)


@router.put("/pages/{page_id}")
async def update_page(page_id: UUID, body: PageUpdate, owner: Owner):
    return await service.update_page(owner.tenant_id, owner.user_id, page_id, body)


@router.delete("/pages/{page_id}", status_code=204)
async def delete_page(page_id: UUID, owner: Owner):
    await service.delete_page(owner.tenant_id, owner.user_id, page_id)


@router.get("/pages/{page_id}/records")
async def page_records(page_id: UUID, owner: Owner):
    return await pages.records(owner.tenant_id, page_id)


@router.get("/sources")
async def list_sources(owner: Owner):
    return await sources.list_sources(owner.tenant_id)


async def _bounded_stream(request: Request, limit: int) -> AsyncGenerator[bytes, None]:
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise ApiError("The upload exceeds the request size limit.", status_code=413)
        yield chunk


async def _read_upload(request: Request, settings: KnowledgeSettings) -> list[sources.Original]:
    media = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media == "application/json":
        # Escaped Unicode can occupy up to 12 JSON bytes per code point.
        cap = min(12 * settings.max_text_chars, 6 * settings.max_upload_bytes) + 8192
        raw = bytearray()
        async for part in _bounded_stream(request, cap):
            raw.extend(part)
        try:
            body = PastedSource.model_validate_json(raw)
        except ValidationError as exc:
            raise RequestValidationError([{**error, "loc": ("body", *error["loc"])} for error in exc.errors()]) from exc
        if len(body.text) > settings.max_text_chars:
            raise ApiError("Pasted text exceeds the knowledge text limit.", status_code=413)
        return [sources.Original(title=body.title, data=body.text.encode())]
    if media != "multipart/form-data":
        raise ApiError("Send multipart files or a JSON object with title and text.", status_code=415)
    parser = MultiPartParser(
        request.headers,
        _bounded_stream(request, settings.max_upload_bytes + 8192 * settings.max_files),
        max_files=settings.max_files,
        max_fields=0,
    )
    try:
        form = await parser.parse()
    except MultiPartException as exc:
        raise BadRequest(exc.message) from exc
    try:
        originals = []
        total = 0
        for field, upload in form.multi_items():
            if not isinstance(upload, UploadFile) or field != "files" or not upload.filename:
                raise BadRequest("Provide uploaded files using the files field.")
            filename = sources.clean_filename(upload.filename)
            sources.validate_extension(sources.extension(filename), settings)
            if len(filename) > 255:
                raise BadRequest("A source filename exceeds 255 characters.")
            if upload.size is not None and upload.size > settings.max_file_bytes:
                raise ApiError("A source exceeds the per-file size limit.", status_code=413)
            data = await upload.read(settings.max_file_bytes + 1)
            total += len(data)
            if total > settings.max_upload_bytes:
                raise ApiError("The upload exceeds the combined size limit.", status_code=413)
            originals.append(sources.Original(title=PurePosixPath(filename).stem, data=data, filename=filename))
        return originals
    finally:
        await form.close()


@router.post("/sources", status_code=201)
async def upload_sources(request: Request, owner: Owner):
    settings = get_knowledge_settings()
    originals = await _read_upload(request, settings)
    return await sources.create_many(owner.tenant_id, owner.user_id, originals, settings)


@router.get("/sources/{source_id}")
async def get_source(source_id: UUID, owner: Owner):
    return await sources.get(owner.tenant_id, source_id)


@router.post("/sources/{source_id}/retry")
async def retry_source(source_id: UUID, owner: Owner):
    return await sources.retry(owner.tenant_id, source_id)


@router.delete("/sources/{source_id}", status_code=204)
async def delete_source(source_id: UUID, owner: Owner):
    await sources.remove(owner.tenant_id, source_id, owner.user_id)


@router.get("/sources/{source_id}/download")
async def download_source(source_id: UUID, owner: Owner):
    source, data = await sources.original(owner.tenant_id, source_id)
    filename = quote(source["filename"] or f"{source['title']}.txt", safe="")
    return Response(
        data,
        media_type=source["content_type"] or "application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/search")
async def search(owner: Owner, q: SearchQuery, limit: Limit = 8):
    return await agent.search(owner.tenant_id, q, limit)


@router.get("/proposals")
async def list_proposals(owner: Owner, status: ProposalStatus | None = None):
    return await proposals.list_proposals(owner.tenant_id, status)


@router.post("/proposals/{proposal_id}/accept")
async def accept_proposal(proposal_id: UUID, owner: Owner):
    return await proposals.decide(owner.tenant_id, proposal_id, accept=True, actor_id=owner.user_id)


@router.post("/proposals/{proposal_id}/reject")
async def reject_proposal(proposal_id: UUID, owner: Owner):
    return await proposals.decide(owner.tenant_id, proposal_id, accept=False, actor_id=owner.user_id)


@router.get("/log")
async def list_log(owner: Owner, limit: Annotated[int, Query(ge=1, le=500)] = 100):
    return await journal.list_entries(owner.tenant_id, limit)


@router.get("/stats")
async def stats(owner: Owner):
    return await service.stats(owner.tenant_id)


@router.get("/export")
async def export(owner: Owner):
    return Response(
        await service.export(owner.tenant_id),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="knowledge.zip"'},
    )


async def _bearer_link(link_public_id: str, bearer: Bearer) -> LinkContext:
    link = await links.verify_token(link_public_id, bearer.credentials) if bearer else None
    if link is None:
        raise Unauthorized("A valid link bearer token is required.", headers={"WWW-Authenticate": "Bearer"})
    return link


VerifiedLink = Annotated[LinkContext, Depends(_bearer_link)]


@root_router.get("/search")
async def link_search(link: VerifiedLink, q: SearchQuery, limit: Limit = 8):
    await agent.check_access(link, "kb_search")
    return await agent.search(link.tenant_id, q, limit)


@root_router.get("/list")
async def link_list(link: VerifiedLink, parent: PageRef = None, offset: Offset = 0):
    await agent.check_access(link, "kb_list")
    return await agent.list_pages(link.tenant_id, parent, offset)


@root_router.get("/read")
async def link_read(
    link: VerifiedLink,
    page: PageRef = None,
    citation: PageRef = None,
    offset: Offset = 0,
    record_offset: Offset | None = None,
):
    await agent.check_access(link, "kb_read")
    return await agent.read(link.tenant_id, page=page, citation=citation, offset=offset, record_offset=record_offset)


@root_router.get("/llms.txt", response_class=PlainTextResponse)
async def llms_txt(link: VerifiedLink):
    await agent.check_access(link, "kb_list")
    root = f"/kb/l/{link.public_id}"
    result = await agent.list_pages(link.tenant_id)
    lines = ["# Knowledge", "", "## Pages", ""]
    for page in result["pages"]:
        title = page["title"].replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
        title = " ".join(title.splitlines())
        citation = f" ({page['citation_id']})" if page["citation_id"] else ""
        lines.append(f"- [{title}]({root}/read?{urlencode({'page': page['id']})}){citation}")
    if result["next_offset"] is not None:
        lines.append(f"- [More pages]({root}/list?offset={result['next_offset']})")
    return "\n".join(lines) + "\n"
