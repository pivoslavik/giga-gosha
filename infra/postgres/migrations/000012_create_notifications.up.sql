CREATE TYPE notification_kind AS ENUM (
    'refresh_auth',
    'auto_apply_digest',
    'error_messages',
    'application_action_required'
);

CREATE TABLE notifications (
    event_id UUID PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind notification_kind NOT NULL,
    application_id UUID,
    data JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    sent_at TIMESTAMPTZ,
    cancelled_at TIMESTAMPTZ,
    next_part INTEGER NOT NULL DEFAULT 0 CHECK (next_part >= 0),
    claim_token UUID,
    lease_until TIMESTAMPTZ,
    retry_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX idx_notifications_pending
    ON notifications (created_at, event_id)
    WHERE sent_at IS NULL AND cancelled_at IS NULL;

-- Preserve delivery progress and sent event IDs for Kafka replays.
INSERT INTO notifications (
    event_id, user_id, kind, application_id, data,
    created_at, sent_at, next_part, claim_token, lease_until, retry_at
)
SELECT
    event_id,
    user_id,
    (data #>> '{payload,kind}')::notification_kind,
    NULLIF(data #>> '{payload,applicationId}', '')::uuid,
    data,
    created_at,
    sent_at,
    next_part,
    claim_token,
    lease_until,
    retry_at
FROM application_notifications
ON CONFLICT (event_id) DO NOTHING;
