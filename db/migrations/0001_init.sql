-- Demarly v2 baseline schema (foundation, range 0001-0099).
--
-- Conventions
--   * Plain SQL that also runs on Supabase Postgres: gen_random_uuid(), no superuser features
--     beyond CREATE EXTENSION.
--   * Every product table carries tenant_id (ON DELETE CASCADE: deleting a workspace removes its data)
--     and created_at timestamptz. System tables (schema_migrations, recurring_tasks) and the global
--     users / oauth_clients tables are the only exceptions.
--   * Parents expose UNIQUE (tenant_id, id) and children reference them with a composite foreign key,
--     so a row can never point at another tenant's parent, whatever the application code does.
--   * Public ids are short random strings with a prefix (lnk_, agt_, ho_, ...), globally unique.
--   * Vocabularies fixed by docs/build/SPEC.md §4 are CHECK constraints. Vocabularies a feature owns
--     (approval status, grant mode, proposal status, ...) are left open on purpose.
--   * Never edit this file after it has been applied. Add a new migration in your number range.

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS vector;

-- ---------------------------------------------------------------------------------------------
-- Helpers
-- ---------------------------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION set_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$;

-- ---------------------------------------------------------------------------------------------
-- Identity: users (local auth only), tenants, legacy-compatible tenant_connections
-- ---------------------------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS users (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email       text NOT NULL,
    name        text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS users_email_key ON users (lower(email));

CREATE TABLE IF NOT EXISTS tenants (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name           text NOT NULL,
    slug           text,
    owner_user_id  uuid NOT NULL REFERENCES users (id) ON DELETE RESTRICT,
    timezone       text NOT NULL DEFAULT 'UTC',
    settings       jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS tenants_slug_key ON tenants (slug) WHERE slug IS NOT NULL;
CREATE INDEX IF NOT EXISTS tenants_owner_idx ON tenants (owner_user_id);

-- Per-tenant counters for human-readable numbers (HO-0042, SRC-01). See demarly.ids.next_number.
CREATE TABLE IF NOT EXISTS tenant_counters (
    tenant_id   uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    name        text NOT NULL,
    value       bigint NOT NULL DEFAULT 0,
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, name)
);

-- Same name and columns as the legacy table, so the Composio code ports unchanged.
CREATE TABLE IF NOT EXISTS tenant_connections (
    id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id               uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    provider                text NOT NULL,
    composio_connection_id  text,
    status                  text NOT NULL DEFAULT 'active',
    connected_at            timestamptz DEFAULT now(),
    metadata                jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at              timestamptz NOT NULL DEFAULT now(),
    updated_at              timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, provider),
    UNIQUE (tenant_id, id)
);
CREATE INDEX IF NOT EXISTS tenant_connections_tenant_status_idx ON tenant_connections (tenant_id, status);

-- ---------------------------------------------------------------------------------------------
-- Secrets (Fernet ciphertext; see demarly.secrets)
-- ---------------------------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS secrets (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    name        text NOT NULL,                 -- namespaced, e.g. agent/<agent id>/api_key, router/api_key
    ciphertext  text NOT NULL,
    hint        text,                          -- last characters only, safe to show
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, name),
    UNIQUE (tenant_id, id)
);

-- ---------------------------------------------------------------------------------------------
-- Links, tokens, grants, OAuth
-- ---------------------------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS agent_links (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    public_id     text NOT NULL,
    kind          text NOT NULL,
    label         text NOT NULL,
    status        text NOT NULL DEFAULT 'pending',
    scopes        text[] NOT NULL DEFAULT '{}',
    auth_mode     text NOT NULL DEFAULT 'token',
    last_seen_at  timestamptz,
    wake          jsonb NOT NULL DEFAULT '{}'::jsonb,
    config        jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by    uuid REFERENCES users (id) ON DELETE SET NULL,
    revoked_at    timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT agent_links_public_id_key UNIQUE (public_id),
    CONSTRAINT agent_links_tenant_id_id_key UNIQUE (tenant_id, id),
    CONSTRAINT agent_links_kind_check CHECK (
        kind IN ('claude', 'chatgpt', 'grok', 'muse', 'hermes', 'openclaw', 'bridge', 'custom')),
    CONSTRAINT agent_links_status_check CHECK (status IN ('pending', 'active', 'disabled', 'revoked')),
    CONSTRAINT agent_links_auth_mode_check CHECK (auth_mode IN ('token', 'oauth')),
    CONSTRAINT agent_links_scopes_check CHECK (scopes <@ ARRAY[
        'kb:read', 'kb:write', 'connectors:read', 'connectors:write',
        'handoffs:work', 'handoffs:delegate']::text[])
);
CREATE INDEX IF NOT EXISTS agent_links_tenant_idx ON agent_links (tenant_id, created_at);

CREATE TABLE IF NOT EXISTS link_tokens (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    link_id       uuid NOT NULL,
    name          text NOT NULL,
    token_hash    text NOT NULL,               -- sha256 hex of the plaintext; the plaintext is never stored
    token_hint    text,                        -- last 4 characters, for display
    scopes        text[],                      -- NULL = every scope the link holds
    expires_at    timestamptz,                 -- NULL = no expiry
    revoked_at    timestamptz,
    last_used_at  timestamptz,
    created_by    uuid REFERENCES users (id) ON DELETE SET NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT link_tokens_token_hash_key UNIQUE (token_hash),
    CONSTRAINT link_tokens_tenant_id_id_key UNIQUE (tenant_id, id),
    CONSTRAINT link_tokens_link_fkey FOREIGN KEY (tenant_id, link_id)
        REFERENCES agent_links (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT link_tokens_scopes_check CHECK (scopes IS NULL OR scopes <@ ARRAY[
        'kb:read', 'kb:write', 'connectors:read', 'connectors:write',
        'handoffs:work', 'handoffs:delegate']::text[])
);
CREATE INDEX IF NOT EXISTS link_tokens_link_idx ON link_tokens (tenant_id, link_id);

CREATE TABLE IF NOT EXISTS link_grants (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    link_id        uuid NOT NULL,
    resource_type  text NOT NULL,
    resource_key   text NOT NULL,              -- connector toolkit slug, or '*' for the whole knowledge base
    mode           text NOT NULL DEFAULT 'read',
    tools          text[] NOT NULL DEFAULT '{}',
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT link_grants_unique UNIQUE (tenant_id, link_id, resource_type, resource_key),
    CONSTRAINT link_grants_link_fkey FOREIGN KEY (tenant_id, link_id)
        REFERENCES agent_links (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT link_grants_resource_type_check CHECK (resource_type IN ('connector', 'knowledge'))
);

-- OAuth clients register before any tenant is known (dynamic client registration), so tenant_id is
-- nullable here: NULL means a client usable by any workspace that later approves it.
CREATE TABLE IF NOT EXISTS oauth_clients (
    id                          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id                   uuid REFERENCES tenants (id) ON DELETE CASCADE,
    client_id                   text NOT NULL,
    client_secret_hash          text,          -- NULL for public clients (PKCE only)
    client_name                 text NOT NULL DEFAULT '',
    redirect_uris               text[] NOT NULL DEFAULT '{}',
    grant_types                 text[] NOT NULL DEFAULT '{authorization_code,refresh_token}',
    response_types              text[] NOT NULL DEFAULT '{code}',
    token_endpoint_auth_method  text NOT NULL DEFAULT 'none',
    scope                       text,
    client_uri                  text,
    logo_uri                    text,
    metadata                    jsonb NOT NULL DEFAULT '{}'::jsonb,
    last_used_at                timestamptz,
    created_at                  timestamptz NOT NULL DEFAULT now(),
    updated_at                  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT oauth_clients_client_id_key UNIQUE (client_id)
);

-- One row per authorization: the code exchange and the token pair live on the same row.
CREATE TABLE IF NOT EXISTS oauth_grants (
    id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id              uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    link_id                uuid NOT NULL,
    client_id              uuid NOT NULL REFERENCES oauth_clients (id) ON DELETE CASCADE,
    user_id                uuid REFERENCES users (id) ON DELETE SET NULL,
    status                 text NOT NULL DEFAULT 'pending',
    scopes                 text[] NOT NULL DEFAULT '{}',
    resource               text,               -- RFC 8707 resource indicator (the MCP URL)
    redirect_uri           text,
    code_hash              text,
    code_challenge         text,
    code_challenge_method  text,
    code_expires_at        timestamptz,
    code_used_at           timestamptz,
    access_token_hash      text,
    access_expires_at      timestamptz,
    refresh_token_hash     text,
    refresh_expires_at     timestamptz,
    prev_refresh_token_hash text,              -- for refresh-token reuse detection
    last_used_at           timestamptz,
    revoked_at             timestamptz,
    created_at             timestamptz NOT NULL DEFAULT now(),
    updated_at             timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT oauth_grants_tenant_id_id_key UNIQUE (tenant_id, id),
    CONSTRAINT oauth_grants_link_fkey FOREIGN KEY (tenant_id, link_id)
        REFERENCES agent_links (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT oauth_grants_status_check CHECK (status IN ('pending', 'active', 'revoked')),
    CONSTRAINT oauth_grants_scopes_check CHECK (scopes <@ ARRAY[
        'kb:read', 'kb:write', 'connectors:read', 'connectors:write',
        'handoffs:work', 'handoffs:delegate']::text[])
);
CREATE UNIQUE INDEX IF NOT EXISTS oauth_grants_code_hash_key
    ON oauth_grants (code_hash) WHERE code_hash IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS oauth_grants_access_token_hash_key
    ON oauth_grants (access_token_hash) WHERE access_token_hash IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS oauth_grants_refresh_token_hash_key
    ON oauth_grants (refresh_token_hash) WHERE refresh_token_hash IS NOT NULL;
CREATE INDEX IF NOT EXISTS oauth_grants_link_idx ON oauth_grants (tenant_id, link_id);

-- MCP Events callbacks (OpenAI Dot wake, phase 3). Signing secret lives in secrets.
CREATE TABLE IF NOT EXISTS event_subscriptions (
    id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id               uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    link_id                 uuid NOT NULL,
    callback_url            text NOT NULL,
    secret_id               uuid,
    events                  text[] NOT NULL DEFAULT '{}',
    protocol_version        text,
    remote_subscription_id  text,
    status                  text NOT NULL DEFAULT 'active',
    failure_count           integer NOT NULL DEFAULT 0,
    last_delivery_at        timestamptz,
    last_error              text,
    expires_at              timestamptz,
    created_at              timestamptz NOT NULL DEFAULT now(),
    updated_at              timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT event_subscriptions_unique UNIQUE (tenant_id, link_id, callback_url),
    CONSTRAINT event_subscriptions_link_fkey FOREIGN KEY (tenant_id, link_id)
        REFERENCES agent_links (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT event_subscriptions_secret_fkey FOREIGN KEY (tenant_id, secret_id)
        REFERENCES secrets (tenant_id, id) ON DELETE SET NULL (secret_id)
);

-- ---------------------------------------------------------------------------------------------
-- Agents
-- ---------------------------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS agents (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    public_id        text NOT NULL,
    link_id          uuid,
    name             text NOT NULL,
    title            text NOT NULL DEFAULT '',
    capabilities     text NOT NULL DEFAULT '',     -- free text: what this agent is good at
    reports_to       uuid,
    status           text NOT NULL DEFAULT 'offline',
    adapter_type     text NOT NULL DEFAULT 'mailbox',
    adapter_config   jsonb NOT NULL DEFAULT '{}'::jsonb,   -- no secrets here; those go in secrets
    is_orchestrator  boolean NOT NULL DEFAULT false,
    position         jsonb,                        -- {"x": .., "y": ..} on the map; NULL = auto layout
    paused_at        timestamptz,
    last_seen_at     timestamptz,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT agents_public_id_key UNIQUE (public_id),
    CONSTRAINT agents_tenant_id_id_key UNIQUE (tenant_id, id),
    CONSTRAINT agents_link_fkey FOREIGN KEY (tenant_id, link_id)
        REFERENCES agent_links (tenant_id, id) ON DELETE SET NULL (link_id),
    CONSTRAINT agents_reports_to_fkey FOREIGN KEY (tenant_id, reports_to)
        REFERENCES agents (tenant_id, id) ON DELETE SET NULL (reports_to),
    CONSTRAINT agents_not_own_manager CHECK (reports_to IS NULL OR reports_to <> id),
    CONSTRAINT agents_status_check CHECK (status IN ('ready', 'working', 'needs_you', 'offline', 'paused')),
    CONSTRAINT agents_adapter_type_check CHECK (
        adapter_type IN ('mailbox', 'runs_http', 'openclaw_gateway', 'bridge'))
);
-- Handoffs and @mentions address an agent by name, so names are unique per workspace.
CREATE UNIQUE INDEX IF NOT EXISTS agents_tenant_name_key ON agents (tenant_id, lower(name));
CREATE UNIQUE INDEX IF NOT EXISTS agents_one_orchestrator_key ON agents (tenant_id) WHERE is_orchestrator;
CREATE INDEX IF NOT EXISTS agents_link_idx ON agents (tenant_id, link_id);
CREATE INDEX IF NOT EXISTS agents_reports_to_idx ON agents (tenant_id, reports_to);

-- ---------------------------------------------------------------------------------------------
-- Desk: threads and messages
-- ---------------------------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS threads (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    title             text NOT NULL DEFAULT '',
    archived_at       timestamptz,
    -- Allocator for messages.seq: UPDATE threads SET last_message_seq = last_message_seq + 1 ... RETURNING
    -- takes the row lock, so numbers are gapless and commit in order within a thread.
    last_message_seq  bigint NOT NULL DEFAULT 0,
    last_message_at   timestamptz,
    created_by        uuid REFERENCES users (id) ON DELETE SET NULL,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT threads_tenant_id_id_key UNIQUE (tenant_id, id)
);
CREATE INDEX IF NOT EXISTS threads_tenant_recent_idx
    ON threads (tenant_id, coalesce(last_message_at, created_at) DESC);

CREATE TABLE IF NOT EXISTS messages (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    thread_id    uuid NOT NULL,
    seq          bigint NOT NULL,
    kind         text NOT NULL,
    author_type  text NOT NULL DEFAULT 'system',   -- user | orchestrator | agent | system
    author_id    uuid,
    body         text NOT NULL DEFAULT '',
    data         jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT messages_thread_seq_key UNIQUE (thread_id, seq),
    CONSTRAINT messages_tenant_id_id_key UNIQUE (tenant_id, id),
    CONSTRAINT messages_thread_fkey FOREIGN KEY (tenant_id, thread_id)
        REFERENCES threads (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT messages_kind_check CHECK (kind IN (
        'user', 'orchestrator', 'handoff', 'result', 'question', 'approval', 'choice', 'system'))
);
CREATE INDEX IF NOT EXISTS messages_tenant_thread_idx ON messages (tenant_id, thread_id, seq);

-- Remote session id per agent and thread, so follow-ups continue the same conversation.
CREATE TABLE IF NOT EXISTS agent_sessions (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    agent_id      uuid NOT NULL,
    thread_id     uuid,                         -- NULL = the agent's default session
    session_id    text NOT NULL,
    adapter_type  text,
    data          jsonb NOT NULL DEFAULT '{}'::jsonb,
    last_used_at  timestamptz NOT NULL DEFAULT now(),
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT agent_sessions_unique UNIQUE NULLS NOT DISTINCT (tenant_id, agent_id, thread_id),
    CONSTRAINT agent_sessions_agent_fkey FOREIGN KEY (tenant_id, agent_id)
        REFERENCES agents (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT agent_sessions_thread_fkey FOREIGN KEY (tenant_id, thread_id)
        REFERENCES threads (tenant_id, id) ON DELETE CASCADE
);

-- ---------------------------------------------------------------------------------------------
-- Handoffs
-- ---------------------------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS handoffs (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    public_id         text NOT NULL,
    number            bigint,                   -- per-tenant display number (HO-0042); demarly.ids.next_number
    thread_id         uuid,
    -- agent_id and link_id are set on insert and only become NULL when that agent or link is deleted,
    -- so the history of a thread survives removing an agent.
    agent_id          uuid,
    link_id           uuid,
    title             text NOT NULL,
    brief             text NOT NULL DEFAULT '',
    context           jsonb NOT NULL DEFAULT '{}'::jsonb,
    state             text NOT NULL DEFAULT 'queued',
    state_version     integer NOT NULL DEFAULT 0,   -- compare-and-set: UPDATE ... WHERE state_version = $n
    idempotency_key   text,
    lease_expires_at  timestamptz,
    sent_at           timestamptz,
    accepted_at       timestamptz,
    finished_at       timestamptz,
    result            jsonb,
    error             text,
    usage             jsonb,
    cost_usd          numeric(14, 6),               -- NULL = not reported; never treat as zero
    cost_status       text NOT NULL DEFAULT 'unknown',
    created_by_type   text NOT NULL DEFAULT 'orchestrator',
    created_by_id     uuid,
    last_event_seq    bigint NOT NULL DEFAULT 0,    -- allocator for handoff_events.seq (same idea as threads)
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT handoffs_public_id_key UNIQUE (public_id),
    CONSTRAINT handoffs_tenant_id_id_key UNIQUE (tenant_id, id),
    CONSTRAINT handoffs_tenant_number_key UNIQUE (tenant_id, number),
    CONSTRAINT handoffs_thread_fkey FOREIGN KEY (tenant_id, thread_id)
        REFERENCES threads (tenant_id, id) ON DELETE SET NULL (thread_id),
    CONSTRAINT handoffs_agent_fkey FOREIGN KEY (tenant_id, agent_id)
        REFERENCES agents (tenant_id, id) ON DELETE SET NULL (agent_id),
    CONSTRAINT handoffs_link_fkey FOREIGN KEY (tenant_id, link_id)
        REFERENCES agent_links (tenant_id, id) ON DELETE SET NULL (link_id),
    CONSTRAINT handoffs_state_check CHECK (state IN (
        'queued', 'sent', 'accepted', 'working', 'needs_input',
        'done', 'failed', 'cancelled', 'stop_requested', 'expired')),
    CONSTRAINT handoffs_cost_status_check CHECK (cost_status IN ('reported', 'estimated', 'unknown'))
);
CREATE UNIQUE INDEX IF NOT EXISTS handoffs_idempotency_key
    ON handoffs (tenant_id, idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS handoffs_tenant_recent_idx ON handoffs (tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS handoffs_agent_state_idx ON handoffs (tenant_id, agent_id, state, created_at);
CREATE INDEX IF NOT EXISTS handoffs_link_state_idx ON handoffs (tenant_id, link_id, state, created_at);
CREATE INDEX IF NOT EXISTS handoffs_thread_idx ON handoffs (tenant_id, thread_id);
-- Lease sweeps look only at handoffs that are still open.
CREATE INDEX IF NOT EXISTS handoffs_lease_idx ON handoffs (lease_expires_at)
    WHERE state IN ('sent', 'accepted', 'working', 'needs_input', 'stop_requested');

CREATE TABLE IF NOT EXISTS handoff_events (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    handoff_id  uuid NOT NULL,
    seq         bigint NOT NULL,
    kind        text NOT NULL,     -- assistant | thinking | tool_call | tool_result | result | system | stderr | state | ...
    data        jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT handoff_events_handoff_seq_key UNIQUE (handoff_id, seq),
    CONSTRAINT handoff_events_handoff_fkey FOREIGN KEY (tenant_id, handoff_id)
        REFERENCES handoffs (tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS handoff_events_tenant_idx ON handoff_events (tenant_id, handoff_id, seq);

-- ---------------------------------------------------------------------------------------------
-- Approvals
-- ---------------------------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS approvals (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    public_id   text NOT NULL,
    kind        text NOT NULL,
    link_id     uuid,
    agent_id    uuid,
    handoff_id  uuid,
    title       text NOT NULL DEFAULT '',
    payload     jsonb NOT NULL DEFAULT '{}'::jsonb,
    status      text NOT NULL DEFAULT 'pending',   -- vocabulary owned by the connectors package
    result      jsonb,
    decided_by  uuid REFERENCES users (id) ON DELETE SET NULL,
    decided_at  timestamptz,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT approvals_public_id_key UNIQUE (public_id),
    CONSTRAINT approvals_tenant_id_id_key UNIQUE (tenant_id, id),
    CONSTRAINT approvals_kind_check CHECK (kind IN ('connector_write', 'connector_request')),
    CONSTRAINT approvals_link_fkey FOREIGN KEY (tenant_id, link_id)
        REFERENCES agent_links (tenant_id, id) ON DELETE SET NULL (link_id),
    CONSTRAINT approvals_agent_fkey FOREIGN KEY (tenant_id, agent_id)
        REFERENCES agents (tenant_id, id) ON DELETE SET NULL (agent_id),
    CONSTRAINT approvals_handoff_fkey FOREIGN KEY (tenant_id, handoff_id)
        REFERENCES handoffs (tenant_id, id) ON DELETE SET NULL (handoff_id)
);
CREATE INDEX IF NOT EXISTS approvals_tenant_status_idx ON approvals (tenant_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS approvals_handoff_idx ON approvals (tenant_id, handoff_id);
CREATE INDEX IF NOT EXISTS approvals_link_idx ON approvals (tenant_id, link_id);

-- ---------------------------------------------------------------------------------------------
-- Knowledge base
-- ---------------------------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS kb_sources (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    public_id        text NOT NULL,
    number           bigint,                    -- per-tenant number behind citation ids (SRC-01-P01)
    title            text NOT NULL,
    kind             text NOT NULL DEFAULT 'file',     -- file | text | url
    filename         text,
    content_type     text,
    size_bytes       bigint,
    sha256           text,
    blob_key         text,                      -- original, unchanged, in the BlobStore
    status           text NOT NULL DEFAULT 'pending',  -- pending | processing | ready | failed
    error            text,
    metadata         jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by_type  text NOT NULL DEFAULT 'user',
    created_by_id    uuid,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT kb_sources_public_id_key UNIQUE (public_id),
    CONSTRAINT kb_sources_tenant_id_id_key UNIQUE (tenant_id, id),
    CONSTRAINT kb_sources_tenant_number_key UNIQUE (tenant_id, number)
);
CREATE INDEX IF NOT EXISTS kb_sources_tenant_recent_idx ON kb_sources (tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS kb_sources_sha_idx ON kb_sources (tenant_id, sha256);

CREATE TABLE IF NOT EXISTS kb_pages (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    public_id     text NOT NULL,
    source_id     uuid,
    parent_id     uuid,
    slug          text NOT NULL,
    title         text NOT NULL,
    body          text NOT NULL DEFAULT '',     -- markdown
    content_hash  text NOT NULL DEFAULT '',     -- optimistic lock: writers send the hash they read
    kind          text NOT NULL DEFAULT 'page', -- page | index | log
    position      integer NOT NULL DEFAULT 0,
    version       integer NOT NULL DEFAULT 1,
    author_type   text NOT NULL DEFAULT 'user', -- user | agent | system
    author_id     uuid,
    archived_at   timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT kb_pages_public_id_key UNIQUE (public_id),
    CONSTRAINT kb_pages_tenant_id_id_key UNIQUE (tenant_id, id),
    CONSTRAINT kb_pages_slug_key UNIQUE NULLS NOT DISTINCT (tenant_id, parent_id, slug),
    CONSTRAINT kb_pages_not_own_parent CHECK (parent_id IS NULL OR parent_id <> id),
    CONSTRAINT kb_pages_source_fkey FOREIGN KEY (tenant_id, source_id)
        REFERENCES kb_sources (tenant_id, id) ON DELETE SET NULL (source_id),
    CONSTRAINT kb_pages_parent_fkey FOREIGN KEY (tenant_id, parent_id)
        REFERENCES kb_pages (tenant_id, id) ON DELETE SET NULL (parent_id)
);
CREATE INDEX IF NOT EXISTS kb_pages_tree_idx ON kb_pages (tenant_id, parent_id, position, title);
CREATE INDEX IF NOT EXISTS kb_pages_source_idx ON kb_pages (tenant_id, source_id);

CREATE TABLE IF NOT EXISTS kb_records (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    page_id          uuid NOT NULL,
    source_id        uuid,
    citation_id      text NOT NULL,             -- stable, shown to users and agents (SRC-01-P01)
    ordinal          integer NOT NULL,
    heading          text NOT NULL DEFAULT '',
    text             text NOT NULL,
    content_hash     text,
    token_count      integer,
    tsv              tsvector GENERATED ALWAYS AS (
                         setweight(to_tsvector('english', coalesce(heading, '')), 'A')
                         || setweight(to_tsvector('english', coalesce(text, '')), 'B')
                     ) STORED,
    -- No fixed dimension: the embedding model is configurable. The knowledge package adds an HNSW
    -- index for the dimension in use, e.g. ON kb_records USING hnsw ((embedding::vector(1536)) vector_cosine_ops).
    embedding        vector,
    embedding_model  text,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT kb_records_citation_key UNIQUE (tenant_id, citation_id),
    CONSTRAINT kb_records_tenant_id_id_key UNIQUE (tenant_id, id),
    CONSTRAINT kb_records_page_fkey FOREIGN KEY (tenant_id, page_id)
        REFERENCES kb_pages (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT kb_records_source_fkey FOREIGN KEY (tenant_id, source_id)
        REFERENCES kb_sources (tenant_id, id) ON DELETE SET NULL (source_id)
);
CREATE INDEX IF NOT EXISTS kb_records_tsv_idx ON kb_records USING gin (tsv);
CREATE INDEX IF NOT EXISTS kb_records_page_idx ON kb_records (tenant_id, page_id, ordinal);
CREATE INDEX IF NOT EXISTS kb_records_source_idx ON kb_records (tenant_id, source_id);

CREATE TABLE IF NOT EXISTS kb_proposals (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    public_id       text NOT NULL,
    page_id         uuid,                       -- NULL = proposal to create a page
    kind            text NOT NULL DEFAULT 'edit',      -- edit | create | delete
    summary         text NOT NULL DEFAULT '',   -- why the agent proposes this
    proposed_title  text,
    proposed_body   text,
    proposed_parent_id uuid,
    proposed_slug   text,
    base_hash       text,                       -- content_hash the agent read; stale proposals are detectable
    status          text NOT NULL DEFAULT 'pending',   -- pending | accepted | rejected | superseded
    link_id         uuid,
    agent_id        uuid,
    agent_name      text,
    decided_by      uuid REFERENCES users (id) ON DELETE SET NULL,
    decided_at      timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT kb_proposals_public_id_key UNIQUE (public_id),
    CONSTRAINT kb_proposals_tenant_id_id_key UNIQUE (tenant_id, id),
    CONSTRAINT kb_proposals_page_fkey FOREIGN KEY (tenant_id, page_id)
        REFERENCES kb_pages (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT kb_proposals_parent_fkey FOREIGN KEY (tenant_id, proposed_parent_id)
        REFERENCES kb_pages (tenant_id, id) ON DELETE SET NULL (proposed_parent_id),
    CONSTRAINT kb_proposals_link_fkey FOREIGN KEY (tenant_id, link_id)
        REFERENCES agent_links (tenant_id, id) ON DELETE SET NULL (link_id),
    CONSTRAINT kb_proposals_agent_fkey FOREIGN KEY (tenant_id, agent_id)
        REFERENCES agents (tenant_id, id) ON DELETE SET NULL (agent_id)
);
CREATE INDEX IF NOT EXISTS kb_proposals_status_idx ON kb_proposals (tenant_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS kb_proposals_page_idx ON kb_proposals (tenant_id, page_id);

-- Append-only change log of the knowledge base.
CREATE TABLE IF NOT EXISTS kb_log (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    seq          bigserial NOT NULL,
    action       text NOT NULL,
    page_id      uuid,
    source_id    uuid,
    proposal_id  uuid,
    actor_type   text NOT NULL DEFAULT 'system',
    actor_id     uuid,
    summary      text NOT NULL DEFAULT '',
    details      jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT kb_log_page_fkey FOREIGN KEY (tenant_id, page_id)
        REFERENCES kb_pages (tenant_id, id) ON DELETE SET NULL (page_id),
    CONSTRAINT kb_log_source_fkey FOREIGN KEY (tenant_id, source_id)
        REFERENCES kb_sources (tenant_id, id) ON DELETE SET NULL (source_id),
    CONSTRAINT kb_log_proposal_fkey FOREIGN KEY (tenant_id, proposal_id)
        REFERENCES kb_proposals (tenant_id, id) ON DELETE SET NULL (proposal_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS kb_log_seq_key ON kb_log (seq);
CREATE INDEX IF NOT EXISTS kb_log_tenant_seq_idx ON kb_log (tenant_id, seq DESC);

-- ---------------------------------------------------------------------------------------------
-- Activity and usage
-- ---------------------------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS activity_log (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    seq          bigserial NOT NULL,
    actor_type   text NOT NULL,                 -- user | link | agent | orchestrator | system
    actor_id     uuid,
    action       text NOT NULL,                 -- dotted verb, e.g. link.created, mcp.call
    entity_type  text,
    entity_id    text,                          -- uuid, public id or tool name, as text
    details      jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS activity_log_seq_key ON activity_log (seq);
CREATE INDEX IF NOT EXISTS activity_log_tenant_seq_idx ON activity_log (tenant_id, seq DESC);
CREATE INDEX IF NOT EXISTS activity_log_entity_idx ON activity_log (tenant_id, entity_type, entity_id, seq DESC);

CREATE TABLE IF NOT EXISTS usage_events (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    kind             text NOT NULL,             -- router | embedding | agent | connector
    provider         text,
    model            text,
    agent_id         uuid,
    link_id          uuid,
    handoff_id       uuid,
    input_tokens     bigint,
    output_tokens    bigint,
    cached_tokens    bigint,
    quantity         numeric(18, 6),            -- for units that are not tokens (calls, characters)
    unit             text,
    cost_usd         numeric(14, 6),            -- NULL = unknown
    cost_status      text NOT NULL DEFAULT 'unknown',
    billing_type     text NOT NULL DEFAULT 'unknown',  -- metered | subscription | unknown
    idempotency_key  text,
    details          jsonb NOT NULL DEFAULT '{}'::jsonb,
    occurred_at      timestamptz NOT NULL DEFAULT now(),
    created_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT usage_events_cost_status_check CHECK (cost_status IN ('reported', 'estimated', 'unknown')),
    CONSTRAINT usage_events_agent_fkey FOREIGN KEY (tenant_id, agent_id)
        REFERENCES agents (tenant_id, id) ON DELETE SET NULL (agent_id),
    CONSTRAINT usage_events_link_fkey FOREIGN KEY (tenant_id, link_id)
        REFERENCES agent_links (tenant_id, id) ON DELETE SET NULL (link_id),
    CONSTRAINT usage_events_handoff_fkey FOREIGN KEY (tenant_id, handoff_id)
        REFERENCES handoffs (tenant_id, id) ON DELETE SET NULL (handoff_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS usage_events_idempotency_key
    ON usage_events (tenant_id, idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS usage_events_tenant_time_idx ON usage_events (tenant_id, occurred_at DESC);
CREATE INDEX IF NOT EXISTS usage_events_handoff_idx ON usage_events (tenant_id, handoff_id);

-- ---------------------------------------------------------------------------------------------
-- Jobs, recurring tasks, event outbox (see demarly.jobs and demarly.events)
-- ---------------------------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS jobs (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    kind          text NOT NULL,
    payload       jsonb NOT NULL DEFAULT '{}'::jsonb,
    status        text NOT NULL DEFAULT 'queued',
    attempts      integer NOT NULL DEFAULT 0,
    max_attempts  integer NOT NULL DEFAULT 5,
    run_at        timestamptz NOT NULL DEFAULT now(),
    locked_at     timestamptz,                  -- heartbeat while running; stale = worker lost
    locked_by     text,
    last_error    text,
    dedupe_key    text,
    finished_at   timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT jobs_status_check CHECK (status IN ('queued', 'running', 'done', 'failed', 'cancelled')),
    CONSTRAINT jobs_attempts_check CHECK (attempts >= 0 AND max_attempts >= 1)
);
-- Claim order.
CREATE INDEX IF NOT EXISTS jobs_claim_idx ON jobs (run_at, created_at) WHERE status = 'queued';
CREATE INDEX IF NOT EXISTS jobs_running_idx ON jobs (locked_at) WHERE status = 'running';
CREATE INDEX IF NOT EXISTS jobs_tenant_idx ON jobs (tenant_id, kind, created_at DESC);
-- At most one live job per (tenant, kind, dedupe_key).
CREATE UNIQUE INDEX IF NOT EXISTS jobs_dedupe_key
    ON jobs (tenant_id, kind, dedupe_key)
    WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'running');

-- System table: one row per @recurring task so several API processes run each tick once.
CREATE TABLE IF NOT EXISTS recurring_tasks (
    name          text PRIMARY KEY,
    last_run_at   timestamptz,
    last_status   text,
    last_error    text,
    run_count     bigint NOT NULL DEFAULT 0,
    created_at    timestamptz NOT NULL DEFAULT now()
);

-- Event payloads too large for NOTIFY (8000 bytes) are parked here and re-read by listeners.
CREATE TABLE IF NOT EXISTS event_outbox (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    topic       text NOT NULL,
    payload     jsonb NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS event_outbox_created_idx ON event_outbox (created_at);

-- ---------------------------------------------------------------------------------------------
-- updated_at triggers
-- ---------------------------------------------------------------------------------------------

DO $$
DECLARE
    t text;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'users', 'tenants', 'tenant_connections', 'secrets', 'agent_links', 'link_grants',
        'oauth_clients', 'oauth_grants', 'event_subscriptions', 'agents', 'threads', 'agent_sessions',
        'handoffs', 'approvals', 'kb_sources', 'kb_pages', 'kb_records', 'kb_proposals', 'jobs'
    ] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS %I ON %I', t || '_set_updated_at', t);
        EXECUTE format(
            'CREATE TRIGGER %I BEFORE UPDATE ON %I FOR EACH ROW EXECUTE FUNCTION set_updated_at()',
            t || '_set_updated_at', t);
    END LOOP;
END;
$$;
