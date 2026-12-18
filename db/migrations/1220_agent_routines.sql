-- Routines: saved prompts a Demarly-managed agent runs on a schedule, and their run history.
-- Each scheduled or manual run becomes an ordinary handoff, so it shows up wherever handoffs do.

CREATE TABLE IF NOT EXISTS agent_routines (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    agent_id      uuid NOT NULL,
    name          text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 120),
    instructions  text NOT NULL CHECK (char_length(instructions) BETWEEN 1 AND 20000),
    -- {"kind": "hourly", "minute": 0} | {"kind": "daily", "time": "09:00"} | {"kind": "weekdays", "time": "09:00"}
    -- | {"kind": "weekly", "time": "09:00", "days": [1]} | {"kind": "cron", "expr": "*/30 * * * *"}
    schedule      jsonb NOT NULL,
    timezone      text NOT NULL DEFAULT 'UTC',
    enabled       boolean NOT NULL DEFAULT true,
    next_run_at   timestamptz,
    last_run_at   timestamptz,
    last_status   text CHECK (last_status IN ('queued', 'running', 'done', 'failed', 'cancelled', 'skipped')),
    created_by    uuid,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT agent_routines_tenant_id_key UNIQUE (tenant_id, id),
    CONSTRAINT agent_routines_agent_fkey FOREIGN KEY (tenant_id, agent_id)
        REFERENCES agents (tenant_id, id) ON DELETE CASCADE
);

-- The scheduler scans only enabled routines that have a next time.
CREATE INDEX IF NOT EXISTS agent_routines_due
    ON agent_routines (next_run_at) WHERE enabled AND next_run_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS agent_routines_agent
    ON agent_routines (tenant_id, agent_id, created_at);

CREATE TABLE IF NOT EXISTS agent_routine_runs (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    routine_id    uuid NOT NULL,
    handoff_id    uuid,
    source        text NOT NULL CHECK (source IN ('schedule', 'manual')),
    status        text NOT NULL DEFAULT 'queued'
                  CHECK (status IN ('queued', 'running', 'done', 'failed', 'cancelled', 'skipped')),
    scheduled_for timestamptz NOT NULL DEFAULT now(),
    started_at    timestamptz,
    finished_at   timestamptz,
    summary       text,
    error         text,
    created_by    uuid,
    created_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT agent_routine_runs_routine_fkey FOREIGN KEY (tenant_id, routine_id)
        REFERENCES agent_routines (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT agent_routine_runs_handoff_fkey FOREIGN KEY (tenant_id, handoff_id)
        REFERENCES handoffs (tenant_id, id) ON DELETE SET NULL (handoff_id)
);

CREATE INDEX IF NOT EXISTS agent_routine_runs_history
    ON agent_routine_runs (tenant_id, routine_id, created_at DESC);
-- Runs that still need their outcome copied from the handoff.
CREATE INDEX IF NOT EXISTS agent_routine_runs_open
    ON agent_routine_runs (created_at) WHERE status IN ('queued', 'running');
-- At most one open run per routine: a slow run never stacks up behind itself.
CREATE UNIQUE INDEX IF NOT EXISTS agent_routine_runs_one_open
    ON agent_routine_runs (routine_id) WHERE status IN ('queued', 'running');
