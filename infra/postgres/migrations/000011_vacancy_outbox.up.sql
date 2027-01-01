CREATE TABLE vacancy_outbox (
    event_id UUID PRIMARY KEY,
    vacancy_id TEXT NOT NULL REFERENCES vacancies(vacancy_id),
    revision INTEGER NOT NULL CHECK (revision > 0),
    occurred_at TIMESTAMPTZ NOT NULL,
    url TEXT NOT NULL,
    title TEXT NOT NULL,
    responsibilities TEXT NOT NULL,
    published_at TIMESTAMPTZ,
    city TEXT,
    work_format TEXT,
    schedule TEXT,
    published_to_kafka_at TIMESTAMPTZ,
    publish_after TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    claim_token UUID,
    lease_until TIMESTAMPTZ,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    UNIQUE (vacancy_id, revision)
);

-- Preserve the event ID, delivery state and snapshot of the preview version.
INSERT INTO vacancy_outbox (
    event_id, vacancy_id, revision, occurred_at, url, title, responsibilities,
    published_at, city, work_format, schedule, published_to_kafka_at,
    publish_after, attempts, last_error
)
SELECT pending_event_id, vacancy_id, revision, event_occurred_at, url, title,
       responsibilities, published_at, city, work_format, schedule,
       CASE WHEN is_shipped THEN last_updated_at END,
       COALESCE(publish_after, clock_timestamp()), publish_attempts, last_publish_error
FROM vacancies;

CREATE INDEX vacancy_outbox_due ON vacancy_outbox (publish_after, occurred_at)
    WHERE published_to_kafka_at IS NULL;

ALTER TABLE vacancies
    ADD COLUMN details_checked_at TIMESTAMPTZ,
    DROP COLUMN publish_after, DROP COLUMN publish_claim_token,
    DROP COLUMN publish_lease_until, DROP COLUMN publish_attempts,
    DROP COLUMN last_publish_error, DROP COLUMN pending_event_id,
    DROP COLUMN event_occurred_at;
