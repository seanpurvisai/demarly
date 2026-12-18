-- Bind each OAuth event subscription to its issuing grant and target mailbox.
-- Older unbound rows are ineligible for delivery.
ALTER TABLE event_subscriptions
    DROP CONSTRAINT IF EXISTS event_subscriptions_unique,
    ADD COLUMN IF NOT EXISTS grant_id uuid,
    ADD COLUMN IF NOT EXISTS agent_id uuid,
    ADD COLUMN IF NOT EXISTS verified_at timestamptz,
    ADD COLUMN IF NOT EXISTS signing_credentials text,
    ADD CONSTRAINT dot_event_grant_fkey FOREIGN KEY (tenant_id, grant_id)
        REFERENCES oauth_grants (tenant_id, id) ON DELETE CASCADE,
    ADD CONSTRAINT dot_event_agent_fkey FOREIGN KEY (tenant_id, agent_id)
        REFERENCES agents (tenant_id, id) ON DELETE CASCADE;

CREATE INDEX IF NOT EXISTS dot_event_mailbox_idx
    ON event_subscriptions (tenant_id, link_id, agent_id)
    WHERE grant_id IS NOT NULL AND status = 'active';
