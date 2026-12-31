import asyncio
import io
import logging
from uuid import UUID
from zipfile import ZipFile

from markitdown import MissingDependencyException, StreamInfo
from markitdown.converters import (
    CsvConverter,
    DocxConverter,
    HtmlConverter,
    PdfConverter,
    PlainTextConverter,
    PptxConverter,
    XlsxConverter,
)

from demarly import db
from demarly.config import get_settings
from demarly.errors import ApiError, NotFound
from demarly.jobs import Job, JobFailed, job_handler, recurring
from demarly.storage import get_blob_store

from . import journal, pages, sources
from .markdown import prepare
from .retrieval import EmbeddingError, embed
from .settings import KnowledgeSettings, get_knowledge_settings

logger = logging.getLogger(__name__)
_CONVERTERS = {
    ".pdf": PdfConverter,
    ".docx": DocxConverter,
    ".pptx": PptxConverter,
    ".xlsx": XlsxConverter,
    ".htm": HtmlConverter,
    ".html": HtmlConverter,
    ".md": PlainTextConverter,
    ".txt": PlainTextConverter,
    ".csv": CsvConverter,
}


class InvalidSource(ValueError):
    pass


def _convert(row: dict, data: bytes, settings: KnowledgeSettings) -> str:
    ext = sources.extension(row["filename"])
    try:
        sources.validate_extension(ext, settings)
    except ApiError as exc:
        raise InvalidSource(exc.message) from exc
    stream = io.BytesIO(data)
    try:
        if ext in {".docx", ".pptx", ".xlsx"}:
            with ZipFile(stream) as archive:
                if sum(item.file_size for item in archive.infolist()) > settings.max_expanded_bytes:
                    raise InvalidSource("The expanded source exceeds the size limit.")
            stream.seek(0)
        info = StreamInfo(
            extension=ext,
            mimetype=row["content_type"],
            filename=row["filename"],
            charset="utf-8" if row["kind"] == "text" else None,
        )
        # Dispatch only to the selected local MarkItDown converter. Disable embedded image output.
        result = _CONVERTERS[ext]().convert(stream, info, keep_data_uris=False, heading_style="ATX")
    except InvalidSource:
        raise
    except MissingDependencyException as exc:
        raise InvalidSource(f"Install the MarkItDown {ext[1:]} extra to ingest {ext} files.") from exc
    except Exception as exc:
        raise InvalidSource(f"Could not convert this {ext} file. Check that it opens and is not encrypted.") from exc
    body = result.markdown.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    if not body.strip():
        raise InvalidSource("No text could be extracted from this source.")
    if len(body) > settings.max_text_chars:
        raise InvalidSource("The converted text exceeds the knowledge text limit.")
    return body


async def _claim(job: Job, source_id: UUID) -> dict | None:
    async with db.transaction():
        try:
            row = await sources.get_row(job.tenant_id, source_id, lock=True)
        except NotFound:
            return None
        if (
            row["ingest_job_id"] != job.id
            or row["status"] not in {"pending", "processing"}
            or row["ingest_attempt"] >= job.attempts
        ):
            return None
        await db.execute(
            """
            UPDATE kb_sources SET status = 'processing', ingest_attempt = $3
            WHERE tenant_id = $1 AND id = $2
            """,
            job.tenant_id,
            source_id,
            job.attempts,
        )
        if row["status"] != "processing":
            await sources.emit(job.tenant_id, source_id)
        return row


def _current(row: dict, job: Job) -> bool:
    return row["status"] == "processing" and row["ingest_job_id"] == job.id and row["ingest_attempt"] == job.attempts


async def _fail(tenant_id: UUID, source_id: UUID, job_id: UUID, attempt: int, message: str) -> None:
    async with db.transaction():
        changed = await db.execute_count(
            """
            UPDATE kb_sources SET status = 'failed', error = $5
            WHERE tenant_id = $1 AND id = $2 AND ingest_job_id = $3 AND ingest_attempt = $4
                AND status IN ('pending', 'processing')
            """,
            tenant_id,
            source_id,
            job_id,
            attempt,
            message,
        )
        if changed:
            await journal.append(tenant_id, "source.failed", actor_type="system", source_id=source_id, note=message)
            await sources.emit(tenant_id, source_id)


@job_handler("kb.ingest", max_attempts=3, timeout=300)
async def ingest(job: Job) -> None:
    if "page_id" in job.payload:
        await _embed_revision(job)
        return
    source_id = UUID(job.payload["source_id"])
    row = await _claim(job, source_id)
    if row is None:
        return
    try:
        async with asyncio.timeout(270):
            try:
                _, data = await sources.original(job.tenant_id, source_id)
            except NotFound as exc:
                raise InvalidSource("The stored original is missing.") from exc
            body = await asyncio.to_thread(_convert, row, data, get_knowledge_settings())
            prepared = prepare(body)
            chunks, _ = prepared
            vectors, model = await embed(
                [f"{chunk.heading}\n\n{chunk.text}" if chunk.heading else chunk.text for chunk in chunks]
            )
            async with db.transaction():
                await pages.lock_tree(job.tenant_id)
                try:
                    source = await sources.get_row(job.tenant_id, source_id, lock=True)
                except NotFound:
                    return
                if not _current(source, job):
                    return
                current = await db.fetchrow(
                    "SELECT * FROM kb_pages WHERE tenant_id = $1 AND source_id = $2",
                    job.tenant_id,
                    source_id,
                )
                # Only imports write as "system". Anything else is a reviewed revision, which the original
                # must not replace, however long ago this job was queued.
                keep = current is not None and current["author_type"] != "system"
                if keep:
                    page = current
                else:
                    patch = {"body": body} if current else {"title": source["title"], "body": body}
                    page = await pages.save(
                        job.tenant_id,
                        patch,
                        source=source,
                        current=current,
                        actor_type="system",
                        actor_id=None,
                        prepared=prepared,
                        embeddings=vectors,
                        model=model,
                    )
                await db.execute(
                    "UPDATE kb_sources SET status = 'ready', error = NULL WHERE tenant_id = $1 AND id = $2",
                    job.tenant_id,
                    source_id,
                )
                await journal.append(
                    job.tenant_id,
                    "source.ingested",
                    actor_type="system",
                    source_id=source_id,
                    page_id=page["id"],
                    note="Kept the reviewed page. The original was not applied." if keep else "",
                )
                await sources.emit(job.tenant_id, source_id)
    except InvalidSource as exc:
        await _fail(job.tenant_id, source_id, job.id, job.attempts, str(exc))
        raise JobFailed(str(exc)) from exc
    except Exception as exc:
        if job.attempts >= job.max_attempts:
            message = {
                EmbeddingError: "The embeddings endpoint could not prepare this source.",
                TimeoutError: "Preparing the source exceeded the time limit.",
            }.get(type(exc), "The source could not be prepared. Try ingesting it again.")
            await _fail(job.tenant_id, source_id, job.id, job.attempts, message)
            if not isinstance(exc, (EmbeddingError, TimeoutError)):
                logger.exception("Knowledge ingest failed for source %s.", source_id)
            raise JobFailed(message) from exc
        raise


async def _embed_revision(job: Job) -> None:
    settings = get_settings()
    if not settings.embeddings_configured:
        return
    page_id = UUID(job.payload["page_id"])
    revision = job.payload["content_hash"]
    rows = await db.fetch(
        """
        SELECT r.id, r.heading, r.text FROM kb_records r
        JOIN kb_pages p ON (p.tenant_id, p.id) = (r.tenant_id, r.page_id)
        WHERE r.tenant_id = $1 AND r.page_id = $2 AND p.content_hash = $3
          AND (r.embedding IS NULL OR r.embedding_model IS DISTINCT FROM $4)
        ORDER BY r.ordinal
        """,
        job.tenant_id,
        page_id,
        revision,
        settings.embeddings_model,
    )
    vectors, model = await embed(
        [f"{row['heading']}\n\n{row['text']}" if row["heading"] else row["text"] for row in rows]
    )
    if vectors is None:
        return
    async with db.transaction():
        await pages.lock_tree(job.tenant_id)
        current_hash = await db.fetchval(
            "SELECT content_hash FROM kb_pages WHERE tenant_id = $1 AND id = $2",
            job.tenant_id,
            page_id,
        )
        if current_hash != revision:
            return
        await db.executemany(
            """
            UPDATE kb_records SET embedding = $4, embedding_model = $5
            WHERE tenant_id = $1 AND page_id = $2 AND id = $3
            """,
            [(job.tenant_id, page_id, row["id"], vector, model) for row, vector in zip(rows, vectors, strict=True)],
        )


@job_handler("kb.delete_original")
async def delete_original(job: Job) -> None:
    await get_blob_store().delete(job.tenant_id, job.payload["key"])


@recurring("kb.reconcile_ingest", every=30)
async def reconcile_ingest() -> None:
    # The job reaper can exhaust an attempt after its process has died.
    failed = await db.fetch(
        """
        SELECT s.tenant_id, s.id, s.ingest_job_id, s.ingest_attempt
        FROM kb_sources s JOIN jobs j ON (j.tenant_id, j.id) = (s.tenant_id, s.ingest_job_id)
        WHERE s.status IN ('pending', 'processing') AND j.kind = 'kb.ingest' AND j.status = 'failed'
        ORDER BY j.finished_at LIMIT 100
        """
    )
    for row in failed:
        await _fail(
            row["tenant_id"],
            row["id"],
            row["ingest_job_id"],
            row["ingest_attempt"],
            "The ingest job ended before the source was ready. Try ingesting it again.",
        )
