CREATE TABLE IF NOT EXISTS doorbell_sessions (
    tenant_id uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    agent_id uuid NOT NULL,
    link_id uuid NOT NULL,
    target text NOT NULL,
    session_ciphertext text NOT NULL,
    attention text,
    screenshot_ciphertext text,
    revision uuid NOT NULL DEFAULT gen_random_uuid(),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, agent_id),
    FOREIGN KEY (tenant_id, agent_id) REFERENCES agents (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, link_id) REFERENCES agent_links (tenant_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS doorbell_rings (
    tenant_id uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    handoff_id uuid NOT NULL,
    outcome text NOT NULL CHECK (outcome IN ('started', 'submitted', 'needs_attention', 'uncertain')),
    reason text,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, handoff_id),
    FOREIGN KEY (tenant_id, handoff_id) REFERENCES handoffs (tenant_id, id) ON DELETE CASCADE
);
