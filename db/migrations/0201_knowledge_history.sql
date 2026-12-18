-- Keep proposals in the review history even after the target page is removed.
ALTER TABLE kb_proposals DROP CONSTRAINT IF EXISTS kb_proposals_page_fkey;
ALTER TABLE kb_proposals ADD CONSTRAINT kb_proposals_page_fkey
    FOREIGN KEY (tenant_id, page_id) REFERENCES kb_pages (tenant_id, id)
    ON DELETE SET NULL (page_id);

-- Reserve the generated index slug for databases that already contain wiki pages.
UPDATE kb_pages SET slug = 'index--' || id::text WHERE kind <> 'index' AND slug = 'index';

CREATE INDEX IF NOT EXISTS kb_sources_active_ingest_idx ON kb_sources (tenant_id, ingest_job_id)
    WHERE status IN ('pending', 'processing');
