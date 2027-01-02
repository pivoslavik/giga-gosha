DROP TABLE application_digest_progress;
DELETE FROM application_notification_outbox WHERE application_id IS NULL;
ALTER TABLE application_notification_outbox
    DROP CONSTRAINT notification_target,
    ALTER COLUMN application_id SET NOT NULL;
ALTER TABLE application_attempts DROP COLUMN requested_mode;
