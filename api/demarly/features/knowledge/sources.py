import logging
from dataclasses import dataclass
from pathlib import PurePosixPath
from uuid import UUID

from demarly import db
from demarly.errors import ApiError, NotFound
from demarly.events import publish
from demarly.ids import new_public_id, next_number
from demarly.jobs import enqueue
from demarly.storage import BlobNotFound, BlobRef, get_blob_store, new_blob_key

from . import journal, pages
from .settings import SUPPORTED_TYPES, KnowledgeSettings

logger = logging.getLogger(__name__)
_FIELDS = """
    s.id, s.number, s.title, s.filename, s.content_type AS mime, s.size_bytes AS bytes,
    s.status, s.error, p.id AS page_id, s.created_at
    FROM kb_sources s LEFT JOIN kb_pages p ON (p.tenant_id, p.source_id) = (s.tenant_id, s.id)
"""


@dataclass(frozen=True)
class Original:
    title: str
    data: bytes
    filename: str | None = None


def clean_filename(filename: str) -> str:
    base = PurePosixPath(filename.replace("\\", "/")).name
    return "".join(c for c in base if c.isprintable()).strip()


def extension(filename: str | None) -> str:
    return PurePosixPath(filename).suffix.lower() if filename is not None else ".txt"


def validate_extension(ext: str, settings: KnowledgeSettings) -> None:
    if ext not in settings.extensions:
        allowed = ", ".join(sorted(settings.extensions))
        raise ApiError(f"Unsupported source type. Allowed extensions: {allowed or 'none'}.", status_code=415)


def _shape(row: dict) -> dict:
    return {**row, "citation_prefix": f"SRC-{row['number']:02d}"}


async def list_sources(tenant_id: UUID) -> list[dict]:
    rows = await db.fetch(
        f"SELECT {_FIELDS} WHERE s.tenant_id = $1 ORDER BY s.created_at DESC, s.number DESC",
        tenant_id,
    )
    return [_shape(row) for row in rows]


async def get(tenant_id: UUID, source_id: UUID) -> dict:
    row = await db.fetchrow(f"SELECT {_FIELDS} WHERE s.tenant_id = $1 AND s.id = $2", tenant_id, source_id)
    if row is None:
        raise NotFound("Source not found.")
    return _shape(row)


async def get_row(tenant_id: UUID, source_id: UUID, *, lock: bool = False) -> dict:
    sql = "SELECT * FROM kb_sources WHERE tenant_id = $1 AND id = $2"
    row = await db.fetchrow(sql + (" FOR UPDATE" if lock else ""), tenant_id, source_id)
    if row is None:
        raise NotFound("Source not found.")
    return row


async def emit(tenant_id: UUID, source_id: UUID) -> dict:
    source = await get(tenant_id, source_id)
    await publish(tenant_id, "tenant", {"source": source}, event="kb.source")
    return source


async def _queue(tenant_id: UUID, source_id: UUID) -> dict:
    job = await enqueue("kb.ingest", {"source_id": str(source_id)}, tenant_id=tenant_id, dedupe_key=str(source_id))
    await db.execute(
        """
        UPDATE kb_sources SET status = 'pending', error = NULL, ingest_job_id = $3, ingest_attempt = 0
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id,
        source_id,
        job["id"],
    )
    return await emit(tenant_id, source_id)


async def create_many(
    tenant_id: UUID,
    actor_id: UUID,
    originals: list[Original],
    settings: KnowledgeSettings,
) -> list[dict]:
    if not 1 <= len(originals) <= settings.max_files:
        raise ApiError(f"Send between 1 and {settings.max_files} files.", status_code=400)
    if sum(len(original.data) for original in originals) > settings.max_upload_bytes:
        raise ApiError("The upload exceeds the combined size limit.", status_code=413)
    for original in originals:
        validate_extension(extension(original.filename), settings)
        if len(original.data) > settings.max_file_bytes:
            raise ApiError("A source exceeds the per-file size limit.", status_code=413)
    store = get_blob_store()
    keys: list[str] = []
    refs: list[BlobRef] = []
    created = []
    try:
        for original in originals:
            key = new_blob_key("sources", original.filename or "pasted-text.txt")
            keys.append(key)
            refs.append(
                await store.put(
                    tenant_id, key, original.data, content_type=SUPPORTED_TYPES[extension(original.filename)]
                )
            )
        async with db.transaction():
            for original, ref in zip(originals, refs, strict=True):
                source_id = await db.fetchval(
                    """
                    INSERT INTO kb_sources (
                        tenant_id, public_id, number, title, kind, filename, content_type, size_bytes, sha256,
                        blob_key, created_by_id
                    ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11) RETURNING id
                    """,
                    tenant_id,
                    new_public_id("src"),
                    await next_number(tenant_id, "kb.source"),
                    original.title,
                    "file" if original.filename is not None else "text",
                    original.filename,
                    ref.content_type,
                    ref.size,
                    ref.sha256,
                    ref.key,
                    actor_id,
                )
                await journal.append(
                    tenant_id,
                    "source.uploaded",
                    actor_type="user",
                    actor_id=actor_id,
                    source_id=source_id,
                    note=original.title,
                )
                created.append(await _queue(tenant_id, source_id))
    except BaseException:
        for key in keys:
            try:
                await store.delete(tenant_id, key)
            except Exception:
                logger.exception("Failed to clean up an uncommitted knowledge original.")
        raise
    return created


async def retry(tenant_id: UUID, source_id: UUID) -> dict:
    async with db.transaction():
        row = await get_row(tenant_id, source_id, lock=True)
        active = await db.fetchval(
            """
            SELECT EXISTS (SELECT 1 FROM jobs WHERE tenant_id = $1 AND id = $2
                           AND kind = 'kb.ingest' AND status IN ('queued', 'running'))
            """,
            tenant_id,
            row["ingest_job_id"],
        )
        if active:
            return await get(tenant_id, source_id)
        return await _queue(tenant_id, source_id)


async def original(tenant_id: UUID, source_id: UUID) -> tuple[dict, bytes]:
    row = await get_row(tenant_id, source_id)
    if not row["blob_key"]:
        raise NotFound("Original source file not found.")
    try:
        data = await get_blob_store().get(tenant_id, row["blob_key"])
    except BlobNotFound as exc:
        raise NotFound("Original source file not found.") from exc
    return row, data


async def remove(tenant_id: UUID, source_id: UUID, actor_id: UUID) -> None:
    async with db.transaction():
        await pages.lock_tree(tenant_id)
        row = await get_row(tenant_id, source_id, lock=True)
        page_id = await db.fetchval(
            "SELECT id FROM kb_pages WHERE tenant_id = $1 AND source_id = $2",
            tenant_id,
            source_id,
        )
        await journal.append(
            tenant_id,
            "source.deleted",
            actor_type="user",
            actor_id=actor_id,
            page_id=page_id,
            source_id=source_id,
            note=row["title"],
        )
        if page_id is not None:
            await pages.remove(tenant_id, page_id)
        key = row["blob_key"]
        if key:
            await enqueue("kb.delete_original", {"key": key}, tenant_id=tenant_id, dedupe_key=str(source_id))
        await db.execute("DELETE FROM kb_sources WHERE tenant_id = $1 AND id = $2", tenant_id, source_id)
    if key:
        try:
            await get_blob_store().delete(tenant_id, key)
        except OSError:
            logger.warning("Knowledge original deletion will be retried by the job worker.")
