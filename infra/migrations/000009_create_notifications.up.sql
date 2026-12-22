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
    next_part INTEGER NOT NULL DEFAULT 0 CHECK (next_part >= 0),
    claim_token UUID,
    lease_until TIMESTAMPTZ,
    retry_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX idx_notifications_pending
    ON notifications (retry_at, created_at)
    WHERE sent_at IS NULL;

-- Preserve pending action messages from the previous table and keep their
-- application id separately so the worker can validate status in Python.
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
