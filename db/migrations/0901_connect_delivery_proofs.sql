ALTER TABLE connect_attempts
    DROP CONSTRAINT IF EXISTS connect_attempts_delivery_mode_check,
    ADD CONSTRAINT connect_attempts_delivery_mode_check CHECK (delivery_mode IN (
        'unverified', 'wakes_on_handoff', 'checks_on_schedule', 'checks_when_asked', 'wakes_via_browser'
    )),
    ADD COLUMN IF NOT EXISTS registration_grant_id uuid,
    ADD COLUMN IF NOT EXISTS proof_kind text,
    ADD COLUMN IF NOT EXISTS proof_session_revision uuid,
    ADD COLUMN IF NOT EXISTS test_handoff_id uuid,
    ADD COLUMN IF NOT EXISTS test_receipt_at timestamptz,
    ADD COLUMN IF NOT EXISTS dot_subscription_id uuid,
    ADD COLUMN IF NOT EXISTS routine_ciphertext text,
    ADD COLUMN IF NOT EXISTS routine_correlation uuid,
    ADD COLUMN IF NOT EXISTS schedule_interval_seconds integer,
    ADD COLUMN IF NOT EXISTS schedule_check_in_at timestamptz,
    ADD COLUMN IF NOT EXISTS schedule_id uuid,
    ADD COLUMN IF NOT EXISTS fallback_mode text NOT NULL DEFAULT 'unverified',
    ADD COLUMN IF NOT EXISTS pairing_message_ciphertext text,
    ADD COLUMN IF NOT EXISTS pairing_expires_at timestamptz;

CREATE INDEX IF NOT EXISTS connect_attempts_test_item_idx
    ON connect_attempts (tenant_id, test_handoff_id) WHERE test_handoff_id IS NOT NULL;
