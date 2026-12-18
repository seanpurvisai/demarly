ALTER TABLE kb_pages ADD COLUMN IF NOT EXISTS number bigint;
ALTER TABLE kb_pages ADD COLUMN IF NOT EXISTS wiki_targets text[] NOT NULL DEFAULT '{}';
ALTER TABLE kb_records ADD COLUMN IF NOT EXISTS start_line integer;
ALTER TABLE kb_records ADD COLUMN IF NOT EXISTS end_line integer;
ALTER TABLE kb_sources ADD COLUMN IF NOT EXISTS ingest_job_id uuid;
ALTER TABLE kb_sources ADD COLUMN IF NOT EXISTS ingest_attempt integer NOT NULL DEFAULT 0;

-- Preserve existing canonical slugs and disambiguate any legacy sibling-only collisions.
WITH duplicates AS (
    SELECT tenant_id, id, slug, row_number() OVER (PARTITION BY tenant_id, slug ORDER BY created_at, id) AS n
    FROM kb_pages
)
UPDATE kb_pages p SET slug = d.slug || '--' || d.id::text
FROM duplicates d WHERE p.tenant_id = d.tenant_id AND p.id = d.id AND d.n > 1;

CREATE UNIQUE INDEX IF NOT EXISTS kb_pages_tenant_slug_idx ON kb_pages (tenant_id, slug);
CREATE UNIQUE INDEX IF NOT EXISTS kb_pages_tenant_number_idx ON kb_pages (tenant_id, number);
CREATE UNIQUE INDEX IF NOT EXISTS kb_pages_one_index_idx ON kb_pages (tenant_id) WHERE kind = 'index';
CREATE UNIQUE INDEX IF NOT EXISTS kb_pages_one_source_idx ON kb_pages (tenant_id, source_id) WHERE source_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS kb_pages_wiki_targets_idx ON kb_pages USING gin (wiki_targets);

CREATE INDEX IF NOT EXISTS kb_records_embedding_1536_idx
    ON kb_records USING hnsw ((embedding::vector(1536)) vector_cosine_ops)
    WHERE vector_dims(embedding) = 1536;
