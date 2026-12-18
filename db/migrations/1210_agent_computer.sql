-- The desktop ("computer") of a Demarly-managed agent: whether its screen is up, which screen
-- generation live views were issued for (bumping it revokes every open view), and who holds
-- interactive control. One row per managed agent; it goes when the managed agent goes.
CREATE TABLE IF NOT EXISTS agent_computers (
    tenant_id uuid NOT NULL,
    agent_id uuid NOT NULL,
    state text NOT NULL DEFAULT 'stopped' CHECK (state IN ('stopped', 'booting', 'running', 'error')),
    screen_generation integer NOT NULL DEFAULT 1,
    control_holder text NOT NULL DEFAULT 'none' CHECK (control_holder IN ('none', 'user')),
    control_user_id uuid,
    control_lease_id uuid,
    control_expires_at timestamptz,
    error_code text,
    last_screenshot_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, agent_id),
    FOREIGN KEY (tenant_id, agent_id) REFERENCES managed_agents (tenant_id, agent_id) ON DELETE CASCADE,
    CONSTRAINT agent_computers_control_lease CHECK (
        (control_holder = 'none' AND control_lease_id IS NULL AND control_user_id IS NULL AND control_expires_at IS NULL)
        OR (control_holder = 'user' AND control_lease_id IS NOT NULL AND control_user_id IS NOT NULL
            AND control_expires_at IS NOT NULL)
    )
);
