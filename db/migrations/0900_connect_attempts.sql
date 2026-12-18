CREATE TABLE IF NOT EXISTS connect_attempts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    link_id uuid NOT NULL UNIQUE,
    product text NOT NULL,
    phase text NOT NULL DEFAULT 'waiting' CHECK (phase IN (
        'waiting', 'authorized', 'checking_tools', 'testing_wake', 'connected', 'failed', 'expired'
    )),
    phase_timestamps jsonb NOT NULL DEFAULT jsonb_build_object('waiting', now()),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL DEFAULT (now() + interval '30 minutes'),
    registered_at timestamptz,
    agent_id uuid,
    -- Keep the requested identity even if the card or its old link is removed during setup.
    reconnect_agent_id uuid,
    previous_link_id uuid,
    delivery_mode text NOT NULL DEFAULT 'unverified' CHECK (delivery_mode IN (
        'unverified', 'wakes_on_handoff', 'checks_on_schedule', 'checks_when_asked'
    )),
    delivery_verified_at timestamptz,
    delivery_check_id uuid,
    delivery_check_expires_at timestamptz,
    error_code text,
    FOREIGN KEY (tenant_id, link_id) REFERENCES agent_links (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, agent_id) REFERENCES agents (tenant_id, id) ON DELETE SET NULL (agent_id),
    CHECK ((delivery_mode = 'unverified') = (delivery_verified_at IS NULL)),
    CHECK ((phase = 'testing_wake') = (delivery_check_id IS NOT NULL)),
    CHECK ((delivery_check_id IS NULL) = (delivery_check_expires_at IS NULL))
);

CREATE INDEX IF NOT EXISTS connect_attempts_active_idx
    ON connect_attempts (tenant_id, created_at DESC)
    WHERE phase IN ('waiting', 'authorized', 'checking_tools', 'testing_wake');

CREATE UNIQUE INDEX IF NOT EXISTS connect_attempts_pending_card_idx
    ON connect_attempts (tenant_id, reconnect_agent_id)
    WHERE reconnect_agent_id IS NOT NULL AND phase IN ('waiting', 'authorized', 'checking_tools');

CREATE INDEX IF NOT EXISTS activity_log_mcp_check_in_idx
    ON activity_log (tenant_id, actor_id, created_at DESC)
    WHERE actor_type = 'link' AND action = 'mcp.call' AND entity_id = 'demarly_whoami'
      AND details @> '{"ok":true}'::jsonb;
