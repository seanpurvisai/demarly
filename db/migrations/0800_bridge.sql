CREATE TABLE bridge_devices (
    tenant_id uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    link_id uuid NOT NULL,
    enrollment_hash text NOT NULL UNIQUE,
    enrollment_expires_at timestamptz NOT NULL,
    credential_hash text UNIQUE,
    enrolled_at timestamptz,
    connection_id uuid,
    last_seen_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, link_id),
    FOREIGN KEY (tenant_id, link_id) REFERENCES agent_links (tenant_id, id) ON DELETE CASCADE
);

CREATE TABLE bridge_harnesses (
    tenant_id uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    link_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('claude', 'codex')),
    version text NOT NULL,
    agent_id uuid NOT NULL,
    detected boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, link_id, kind),
    FOREIGN KEY (tenant_id, link_id) REFERENCES bridge_devices (tenant_id, link_id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, agent_id) REFERENCES agents (tenant_id, id) ON DELETE CASCADE
);

CREATE TABLE bridge_runs (
    tenant_id uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    link_id uuid NOT NULL,
    handoff_id uuid NOT NULL,
    instance_id uuid NOT NULL,
    mcp_token_id uuid,
    last_seq bigint NOT NULL DEFAULT 0,
    request_id text,
    question_id text,
    lease_expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, handoff_id),
    FOREIGN KEY (tenant_id, link_id) REFERENCES bridge_devices (tenant_id, link_id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, handoff_id) REFERENCES handoffs (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, mcp_token_id) REFERENCES link_tokens (tenant_id, id) ON DELETE SET NULL (mcp_token_id)
);

CREATE INDEX bridge_runs_by_instance ON bridge_runs (tenant_id, link_id, instance_id);
CREATE INDEX bridge_runs_active_lease ON bridge_runs (lease_expires_at) WHERE mcp_token_id IS NOT NULL;
