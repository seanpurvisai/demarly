-- Connectors and approvals (connectors package, range 0300-0399).
--
-- 1. Columns the approvals inbox needs on top of the fixed ones in 0001:
--    a one-line human summary, the error text of a failed execution, and an expiry.
-- 2. State for the offline FakeProvider (demo apps), so reads reflect earlier writes.

ALTER TABLE approvals ADD COLUMN IF NOT EXISTS summary    text NOT NULL DEFAULT '';
ALTER TABLE approvals ADD COLUMN IF NOT EXISTS error      text;
ALTER TABLE approvals ADD COLUMN IF NOT EXISTS expires_at timestamptz;

CREATE INDEX IF NOT EXISTS approvals_pending_expiry_idx
    ON approvals (expires_at) WHERE status = 'pending' AND expires_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS approvals_link_public_idx ON approvals (tenant_id, link_id, public_id);

CREATE TABLE IF NOT EXISTS connector_fake_records (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    toolkit     text NOT NULL,              -- fake app key: mail, calendar, tasks, crm
    collection  text NOT NULL,              -- messages, events, tasks, contacts, deals, _seeded
    record_key  text NOT NULL,              -- deterministic id shown to agents (msg_0003)
    position    bigint NOT NULL DEFAULT 0,  -- stable ordering
    data        jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT connector_fake_records_key UNIQUE (tenant_id, toolkit, collection, record_key)
);
CREATE INDEX IF NOT EXISTS connector_fake_records_list_idx
    ON connector_fake_records (tenant_id, toolkit, collection, position);
