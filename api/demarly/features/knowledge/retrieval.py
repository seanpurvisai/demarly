import logging
import math
from uuid import UUID

import httpx

from demarly import db
from demarly.config import get_settings
from demarly.net import UnsafeUrlError, safe_client

from .pages import RECORD_FIELDS
from .schemas import RecordHit

logger = logging.getLogger(__name__)
_RECORDS = "FROM kb_records r JOIN kb_pages p ON (p.tenant_id, p.id) = (r.tenant_id, r.page_id)"
_RRF_K = 60


class EmbeddingError(RuntimeError):
    pass


async def embed(texts: list[str]) -> tuple[list[list[float]] | None, str | None]:
    settings = get_settings()
    if not texts or not settings.embeddings_configured:
        return None, None
    base = settings.embeddings_base_url.rstrip("/")
    url = base if base.endswith("/embeddings") else f"{base}/embeddings"
    headers = {}
    if settings.embeddings_api_key:
        headers["Authorization"] = f"Bearer {settings.embeddings_api_key}"
    vectors: list[list[float]] = []
    dimension = None
    try:
        async with safe_client(timeout=15, headers=headers) as client:
            for offset in range(0, len(texts), 64):
                batch = texts[offset : offset + 64]
                response = await client.post(url, json={"model": settings.embeddings_model, "input": batch})
                response.raise_for_status()
                entries = sorted(response.json()["data"], key=lambda entry: entry["index"])
                if [entry["index"] for entry in entries] != list(range(len(batch))):
                    raise ValueError("embedding response does not correspond to the requested input")
                for entry in entries:
                    vector = [float(component) for component in entry["embedding"]]
                    dimension = len(vector) if dimension is None else dimension
                    if not (
                        0 < dimension <= 16_000
                        and len(vector) == dimension
                        and all(math.isfinite(n) and abs(n) <= 3.4e38 for n in vector)
                        and any(vector)
                    ):
                        raise ValueError("invalid embedding vector")
                    vectors.append(vector)
    except (UnsafeUrlError, httpx.HTTPError, ValueError, KeyError, TypeError, OverflowError) as exc:
        raise EmbeddingError("The embeddings endpoint could not embed the knowledge text.") from exc
    return vectors, settings.embeddings_model


async def _keyword(tenant_id: UUID, query: str, limit: int) -> list[dict]:
    hits = await db.fetch(
        f"""
        SELECT {RECORD_FIELDS}, ts_rank_cd(r.tsv, q.term) AS score,
            ts_headline('english', r.text, q.term,
                'StartSel="", StopSel="", MaxWords=28, MinWords=12, MaxFragments=1') AS snippet
        {_RECORDS} CROSS JOIN websearch_to_tsquery('english', $2) AS q(term)
        WHERE r.tenant_id = $1 AND r.tsv @@ q.term
        ORDER BY score DESC, r.citation_id LIMIT $3
        """,
        tenant_id,
        query,
        limit,
    )
    if hits or len(query) > 2:
        return hits
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return await db.fetch(
        f"""
        SELECT {RECORD_FIELDS},
            CASE WHEN r.heading ILIKE $3 || '%' OR r.text ILIKE $3 || '%' THEN 1.0 ELSE 0.5 END AS score,
            substring(r.text FROM greatest(1, strpos(lower(r.text), lower($2)) - 48) FOR 200) AS snippet
        {_RECORDS}
        WHERE r.tenant_id = $1 AND (r.text ILIKE '%' || $3 || '%' OR r.heading ILIKE '%' || $3 || '%')
        ORDER BY score DESC, r.citation_id LIMIT $4
        """,
        tenant_id,
        query,
        escaped,
        limit,
    )


async def _vector(tenant_id: UUID, vector: list[float], model: str, limit: int) -> list[dict]:
    if len(vector) == 1536:
        expression = "r.embedding::vector(1536) <=> $2::vector(1536)"
        dimension = "vector_dims(r.embedding) = 1536"
        args = (tenant_id, vector, model, limit)
    else:
        # Other compatible model dimensions use exact cosine search.
        expression = "r.embedding <=> $2"
        dimension = "vector_dims(r.embedding) = $5"
        args = (tenant_id, vector, model, limit, len(vector))
    async with db.transaction():
        if len(vector) == 1536:
            # Continue scanning the ANN index when the tenant/model filter rejects candidates.
            await db.execute("SET LOCAL hnsw.iterative_scan = 'strict_order'")
        return await db.fetch(
            f"""
            SELECT {RECORD_FIELDS}, left(r.text, 200) AS snippet
            {_RECORDS}
            WHERE r.tenant_id = $1 AND r.embedding_model = $3 AND {dimension}
            ORDER BY {expression} LIMIT $4
            """,
            *args,
        )


async def search_with_mode(tenant_id: UUID, query: str, *, limit: int = 8) -> tuple[list[RecordHit], str]:
    query = query.replace("\0", "").strip()[:500]
    if not query or limit <= 0:
        return [], "keyword"
    limit = min(limit, 50)
    candidates = max(40, limit * 4)
    keyword = await _keyword(tenant_id, query, candidates)
    try:
        vectors, model = await embed([query])
    except EmbeddingError:
        logger.warning("Knowledge embeddings unavailable for search; returning keyword results.")
        vectors, model = None, None
    if vectors is None or model is None:
        return [RecordHit(**hit, match="keyword") for hit in keyword[:limit]], "keyword"

    vector = await _vector(tenant_id, vectors[0], model, candidates)
    ranked: dict[str, dict] = {}
    for match, rows in (("keyword", keyword), ("vector", vector)):
        for rank, hit in enumerate(rows, 1):
            citation = hit["citation_id"]
            score = 1 / (_RRF_K + rank)
            if citation in ranked:
                ranked[citation]["score"] += score
                ranked[citation]["match"] = "both"
            else:
                ranked[citation] = {**hit, "score": score, "match": match}
    results = sorted(ranked.values(), key=lambda hit: (-hit["score"], hit["citation_id"]))
    return [RecordHit(**hit) for hit in results[:limit]], "hybrid"
