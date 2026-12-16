ALTER TABLE applications ADD COLUMN vacancy_revision INTEGER
    CHECK (vacancy_revision > 0);
ALTER TABLE applications ADD COLUMN action JSONB;

CREATE TABLE application_notification_outbox (
    event_id UUID PRIMARY KEY,
    application_id UUID NOT NULL REFERENCES applications(application_id) ON DELETE CASCADE,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    published_at TIMESTAMPTZ
);
