DO $$
BEGIN
    IF EXISTS (SELECT FROM vacancy_outbox o JOIN vacancies v USING (vacancy_id)
               WHERE o.revision <> v.revision AND o.published_to_kafka_at IS NULL) THEN
        RAISE EXCEPTION 'Cannot roll back with outstanding historical revisions';
    END IF;
END $$;
ALTER TABLE vacancies
    DROP COLUMN details_checked_at,
    ADD COLUMN publish_attempts INTEGER NOT NULL DEFAULT 0 CHECK (publish_attempts >= 0),
    ADD COLUMN publish_after TIMESTAMPTZ DEFAULT clock_timestamp(),
    ADD COLUMN publish_claim_token UUID,
    ADD COLUMN publish_lease_until TIMESTAMPTZ,
    ADD COLUMN last_publish_error TEXT,
    ADD COLUMN pending_event_id UUID UNIQUE,
    ADD COLUMN event_occurred_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp();
UPDATE vacancies v
SET pending_event_id = o.event_id, event_occurred_at = o.occurred_at,
    publish_after = o.publish_after, publish_attempts = o.attempts,
    last_publish_error = o.last_error
FROM vacancy_outbox o
WHERE o.vacancy_id = v.vacancy_id AND o.revision = v.revision;
ALTER TABLE vacancies ALTER COLUMN pending_event_id SET NOT NULL;
CREATE INDEX vacancies_publishing_queue ON vacancies(is_shipped, publish_after, last_updated_at);
DROP TABLE vacancy_outbox;
