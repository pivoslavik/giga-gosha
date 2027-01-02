ALTER TABLE application_attempts ADD COLUMN requested_mode application_mode;

ALTER TABLE application_notification_outbox
    ALTER COLUMN application_id DROP NOT NULL,
    ADD CONSTRAINT notification_target CHECK (
        application_id IS NOT NULL OR
        (payload #>> '{payload,kind}') IS NOT DISTINCT FROM 'auto_apply_digest'
    );

CREATE TABLE application_digest_progress (
    singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
    next_hour TIMESTAMPTZ
);
INSERT INTO application_digest_progress DEFAULT VALUES;
