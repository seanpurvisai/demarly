-- OAuth 2.1 for the MCP endpoint (oauth package, range 0600-0699).
--
-- oauth_clients and oauth_grants come from 0001_init.sql. This file adds:
--   * oauth_requests: authorization requests waiting for the user's decision on the consent page.
--     The browser only ever carries the random public_id; every parameter that matters (client,
--     redirect URI, PKCE challenge, resource, scopes, state) stays on the server.
--   * oauth_retired_tokens: refresh tokens that were rotated away, so presenting one again is
--     detected as reuse and revokes the whole grant.
--   * a few columns and indexes on the 0001 tables.

CREATE TABLE IF NOT EXISTS oauth_requests (
    id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id              uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    link_id                uuid NOT NULL,
    public_id              text NOT NULL,       -- oar_<random>; the only thing the browser sees
    client_id              uuid NOT NULL REFERENCES oauth_clients (id) ON DELETE CASCADE,
    redirect_uri           text NOT NULL,
    state                  text,
    scopes                 text[] NOT NULL DEFAULT '{}',
    resource               text NOT NULL,
    code_challenge         text NOT NULL,
    code_challenge_method  text NOT NULL DEFAULT 'S256',
    expires_at             timestamptz NOT NULL,
    decided_at             timestamptz,
    decision               text,                -- approved | denied
    decided_by             uuid REFERENCES users (id) ON DELETE SET NULL,
    grant_id               uuid,
    created_at             timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT oauth_requests_public_id_key UNIQUE (public_id),
    CONSTRAINT oauth_requests_tenant_id_id_key UNIQUE (tenant_id, id),
    CONSTRAINT oauth_requests_link_fkey FOREIGN KEY (tenant_id, link_id)
        REFERENCES agent_links (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT oauth_requests_decision_check CHECK (decision IS NULL OR decision IN ('approved', 'denied')),
    CONSTRAINT oauth_requests_method_check CHECK (code_challenge_method = 'S256'),
    CONSTRAINT oauth_requests_scopes_check CHECK (scopes <@ ARRAY[
        'kb:read', 'kb:write', 'connectors:read', 'connectors:write',
        'handoffs:work', 'handoffs:delegate']::text[])
);
CREATE INDEX IF NOT EXISTS oauth_requests_expires_idx ON oauth_requests (expires_at);

CREATE TABLE IF NOT EXISTS oauth_retired_tokens (
    token_hash  text PRIMARY KEY,               -- sha256 hex of a rotated-away refresh token
    tenant_id   uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    grant_id    uuid NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT oauth_retired_tokens_grant_fkey FOREIGN KEY (tenant_id, grant_id)
        REFERENCES oauth_grants (tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS oauth_retired_tokens_grant_idx ON oauth_retired_tokens (tenant_id, grant_id);

-- Why a grant ended (user, code_reuse, refresh_reuse, client, link_revoked), for the Settings UI.
ALTER TABLE oauth_grants ADD COLUMN IF NOT EXISTS revoked_reason text;
CREATE INDEX IF NOT EXISTS oauth_grants_client_idx ON oauth_grants (client_id);
CREATE INDEX IF NOT EXISTS oauth_grants_link_created_idx ON oauth_grants (tenant_id, link_id, created_at);
