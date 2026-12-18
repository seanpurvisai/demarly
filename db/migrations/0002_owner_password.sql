-- Owner sessions and login throttling for AUTH_MODE=password.
CREATE TABLE IF NOT EXISTS owner_sessions (
    tenant_id   uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    user_id     uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    token_hash  bytea NOT NULL,
    expires_at  timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, token_hash)
);

CREATE TABLE IF NOT EXISTS owner_login_limits (
    tenant_id       uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    client_ip       inet NOT NULL,
    attempts        integer NOT NULL,
    window_ends_at  timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, client_ip)
);

CREATE INDEX IF NOT EXISTS owner_login_limits_expiry_idx ON owner_login_limits (tenant_id, window_ends_at);
