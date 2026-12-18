CREATE TABLE vps_devices (
    tenant_id uuid NOT NULL,
    link_id uuid NOT NULL,
    harness text NOT NULL CHECK (harness IN ('hermes', 'mailbox')),
    agent_id uuid,
    code_hash text UNIQUE,
    code_expires_at timestamptz NOT NULL,
    socket_hash text UNIQUE,
    mcp_token_id uuid,
    connection_id uuid,
    last_seen_at timestamptz,
    PRIMARY KEY (tenant_id, link_id),
    FOREIGN KEY (tenant_id, link_id) REFERENCES agent_links (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, agent_id) REFERENCES agents (tenant_id, id) ON DELETE SET NULL (agent_id),
    FOREIGN KEY (tenant_id, mcp_token_id) REFERENCES link_tokens (tenant_id, id) ON DELETE SET NULL (mcp_token_id)
);

CREATE TABLE vps_redemptions (
    peer_hash text PRIMARY KEY,
    minute timestamptz NOT NULL,
    attempts integer NOT NULL
);

CREATE TABLE vps_runs (
    tenant_id uuid NOT NULL,
    link_id uuid NOT NULL,
    handoff_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    job jsonb NOT NULL,
    last_seq bigint NOT NULL DEFAULT 0,
    control jsonb,
    lease_expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, handoff_id),
    FOREIGN KEY (tenant_id, link_id) REFERENCES vps_devices (tenant_id, link_id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, handoff_id) REFERENCES handoffs (tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX vps_runs_link_idx ON vps_runs (tenant_id, link_id);
CREATE INDEX vps_runs_lease_idx ON vps_runs (lease_expires_at);

CREATE TABLE vps_nudges (
    tenant_id uuid NOT NULL,
    link_id uuid NOT NULL,
    handoff_id uuid NOT NULL,
    revision bigint NOT NULL,
    PRIMARY KEY (tenant_id, link_id, handoff_id),
    FOREIGN KEY (tenant_id, link_id) REFERENCES vps_devices (tenant_id, link_id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, handoff_id) REFERENCES handoffs (tenant_id, id) ON DELETE CASCADE
);
