CREATE TYPE application_mode AS ENUM ('auto', 'manual');

ALTER TABLE applications
    ADD COLUMN mode application_mode;

CREATE INDEX idx_applications_confirmed_auto
    ON applications (user_id, sent_at DESC, application_id DESC)
    WHERE status = 'sent' AND mode = 'auto' AND sent_at IS NOT NULL;
