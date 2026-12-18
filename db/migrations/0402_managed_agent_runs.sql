-- A receipt survives a dispatch worker restart and identifies exactly one remote run.
CREATE TABLE IF NOT EXISTS managed_agent_runs (
    tenant_id       uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agent_id        uuid NOT NULL,
    handoff_id      uuid NOT NULL,
    run_id          uuid NOT NULL DEFAULT gen_random_uuid(),
    sandbox_id      text NOT NULL,
    model_id        text NOT NULL,
    config_revision bigint NOT NULL,
    session_id      uuid NOT NULL,
    input           text NOT NULL,
    last_seq        integer NOT NULL DEFAULT 0 CHECK (last_seq >= 0),
    requested_at    timestamptz,
    acknowledged_at timestamptz,
    finished_at     timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, handoff_id),
    UNIQUE (run_id),
    FOREIGN KEY (tenant_id, agent_id) REFERENCES agents(tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, handoff_id) REFERENCES handoffs(tenant_id, id) ON DELETE CASCADE
);

CREATE UNIQUE INDEX IF NOT EXISTS managed_agent_runs_active
    ON managed_agent_runs (tenant_id, agent_id) WHERE finished_at IS NULL;

CREATE INDEX IF NOT EXISTS managed_agent_runs_pending
    ON managed_agent_runs (created_at) WHERE finished_at IS NULL;
