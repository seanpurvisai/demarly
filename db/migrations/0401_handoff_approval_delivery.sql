ALTER TABLE handoffs
    ADD COLUMN IF NOT EXISTS last_approval_read_seq bigint NOT NULL DEFAULT 0;

CREATE INDEX IF NOT EXISTS handoff_events_approval_idx
    ON handoff_events (tenant_id, handoff_id, seq) WHERE kind = 'approval';
