ALTER TABLE connect_attempts
    ADD COLUMN IF NOT EXISTS grok_schedule_claimed_at timestamptz,
    ADD COLUMN IF NOT EXISTS grok_wake_reported boolean NOT NULL DEFAULT false;

ALTER TABLE connect_attempts
    DROP CONSTRAINT IF EXISTS connect_attempts_check,
    DROP CONSTRAINT IF EXISTS connect_attempts_delivery_verification_check,
    ADD CONSTRAINT connect_attempts_delivery_verification_check CHECK (
        (delivery_mode = 'unverified') = (delivery_verified_at IS NULL)
        OR (product = 'grok_bot' AND delivery_mode = 'checks_on_schedule')
    );
