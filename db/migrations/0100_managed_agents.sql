ALTER TABLE agents ADD COLUMN IF NOT EXISTS archived_at timestamptz;
ALTER TABLE agents DROP CONSTRAINT agents_adapter_type_check;
ALTER TABLE agents ADD CONSTRAINT agents_adapter_type_check CHECK (
    adapter_type IN ('mailbox','runs_http','openclaw_gateway','bridge','boat_managed'));
DROP INDEX agents_tenant_name_key;
CREATE UNIQUE INDEX agents_tenant_name_key ON agents(tenant_id, lower(name)) WHERE archived_at IS NULL;

CREATE TABLE managed_agents (
    tenant_id uuid NOT NULL,
    agent_id uuid NOT NULL,
    model_id text NOT NULL,
    color text NOT NULL,
    config_revision bigint NOT NULL DEFAULT 1,
    state text NOT NULL CHECK (state IN ('provisioning','ready','stopping','stopped','starting','deleting','failed','deleted')),
    sandbox_id text UNIQUE,
    operation_id uuid NOT NULL,
    error_code text,
    PRIMARY KEY (tenant_id,agent_id),
    FOREIGN KEY (tenant_id,agent_id) REFERENCES agents(tenant_id,id) ON DELETE CASCADE
);
CREATE TABLE managed_agent_operations (
    tenant_id uuid NOT NULL,
    agent_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    action text NOT NULL CHECK (action IN ('create','start','stop','restart','delete')),
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','done','failed')),
    restart_stopped boolean NOT NULL DEFAULT false,
    request_key text,
    request_data jsonb,
    error_code text,
    retryable boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id,id),
    UNIQUE (tenant_id,request_key),
    FOREIGN KEY (tenant_id,agent_id) REFERENCES managed_agents(tenant_id,agent_id) ON DELETE CASCADE
);
