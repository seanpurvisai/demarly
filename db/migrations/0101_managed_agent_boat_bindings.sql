ALTER TABLE managed_agents ADD COLUMN provider text NOT NULL DEFAULT 'fake'
    CHECK (provider IN ('fake', 'boat'));
ALTER TABLE managed_agents ADD COLUMN boat_create_requested_at timestamptz;
ALTER TABLE managed_agents ADD COLUMN boat_delete_operation_id text;
ALTER TABLE managed_agents ADD COLUMN boat_delete_confirmed boolean NOT NULL DEFAULT false;
