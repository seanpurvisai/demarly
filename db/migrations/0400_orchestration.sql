-- Orchestration engine (range 0400-0499): bookkeeping the handoff lifecycle needs beyond the
-- baseline columns, and the follow-up queue. Idempotent: safe to run on a database that has it.

ALTER TABLE handoffs
    -- Name of the agent when the handoff was last touched, so history reads well after a delete.
    ADD COLUMN IF NOT EXISTS agent_name           text,
    -- One human sentence about why the handoff is where it is ("Hermes is paused. ...").
    ADD COLUMN IF NOT EXISTS status_note          text,
    -- Dispatch claim: set while one dispatch attempt owns this queued handoff.
    ADD COLUMN IF NOT EXISTS dispatching_since    timestamptz,
    ADD COLUMN IF NOT EXISTS dispatching_by       uuid,          -- the job that made the claim
    ADD COLUMN IF NOT EXISTS dispatch_attempts    integer NOT NULL DEFAULT 0,
    -- How often an unaccepted send went back to the queue (at most once).
    ADD COLUMN IF NOT EXISTS requeue_count        integer NOT NULL DEFAULT 0,
    -- The lease may be renewed up to this moment (24 hours after acceptance).
    ADD COLUMN IF NOT EXISTS lease_cap_at         timestamptz,
    -- Outcome of the wake: delivered | rejected | unknown | none.
    ADD COLUMN IF NOT EXISTS wake_status          text,
    ADD COLUMN IF NOT EXISTS remote_id            text,
    -- The open (or latest) question and its answer.
    ADD COLUMN IF NOT EXISTS question_id          text,
    ADD COLUMN IF NOT EXISTS question             text,
    ADD COLUMN IF NOT EXISTS question_at          timestamptz,
    ADD COLUMN IF NOT EXISTS answer               text,
    ADD COLUMN IF NOT EXISTS answered_at          timestamptz,
    ADD COLUMN IF NOT EXISTS answer_delivered_at  timestamptz,
    ADD COLUMN IF NOT EXISTS answer_message_id    uuid,
    -- Latest progress line, for the card in the thread.
    ADD COLUMN IF NOT EXISTS progress_note        text,
    ADD COLUMN IF NOT EXISTS progress_at          timestamptz,
    ADD COLUMN IF NOT EXISTS follow_up_count      integer NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS follow_ups_pending   integer NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS stop_requested_at    timestamptz,
    -- Set when the user dismisses a failed or expired handoff from "Needs you".
    ADD COLUMN IF NOT EXISTS acknowledged_at      timestamptz;

-- Follow-up messages from the user on an open handoff. The agent receives the undelivered ones on
-- its next handoff_read or handoff_progress call.
CREATE TABLE IF NOT EXISTS handoff_follow_ups (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    handoff_id    uuid NOT NULL,
    body          text NOT NULL,
    message_id    uuid,                         -- the thread message it came from, when there is one
    created_by    uuid REFERENCES users (id) ON DELETE SET NULL,
    delivered_at  timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT handoff_follow_ups_handoff_fkey FOREIGN KEY (tenant_id, handoff_id)
        REFERENCES handoffs (tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS handoff_follow_ups_handoff_idx
    ON handoff_follow_ups (tenant_id, handoff_id, created_at);
-- One follow-up per thread message, so routing a message twice cannot duplicate it.
CREATE UNIQUE INDEX IF NOT EXISTS handoff_follow_ups_message_key
    ON handoff_follow_ups (tenant_id, message_id) WHERE message_id IS NOT NULL;

-- "Needs you": open questions, and failures nobody has dismissed.
CREATE INDEX IF NOT EXISTS handoffs_needs_you_idx ON handoffs (tenant_id, state)
    WHERE state = 'needs_input' OR (state IN ('failed', 'expired') AND acknowledged_at IS NULL);
-- Queue scans: queued handoffs per agent, oldest first.
CREATE INDEX IF NOT EXISTS handoffs_queue_idx ON handoffs (tenant_id, agent_id, created_at)
    WHERE state = 'queued';
