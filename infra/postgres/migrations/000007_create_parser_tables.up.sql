CREATE TABLE vacancies (
    vacancy_id TEXT PRIMARY KEY,
    source platform_source NOT NULL,
    external_id TEXT NOT NULL,
    url TEXT NOT NULL,
    title TEXT NOT NULL,
    responsibilities TEXT NOT NULL,
    published_at TIMESTAMPTZ,
    city TEXT,
    work_format TEXT,
    schedule TEXT,
    revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
    last_updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    is_shipped BOOLEAN NOT NULL DEFAULT FALSE,
    publish_attempts INTEGER NOT NULL DEFAULT 0 CHECK (publish_attempts >= 0),
    publish_after TIMESTAMPTZ DEFAULT clock_timestamp(),
    publish_claim_token UUID,
    publish_lease_until TIMESTAMPTZ,
    last_publish_error TEXT,
    pending_event_id UUID NOT NULL UNIQUE,
    event_occurred_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT vacancies_source_external_id_key UNIQUE (source, external_id)
);

CREATE INDEX vacancies_publishing_queue
    ON vacancies(is_shipped, publish_after, last_updated_at);

CREATE TABLE parser_checkpoints (
    source platform_source PRIMARY KEY,
    last_successful_check_at TIMESTAMPTZ NOT NULL
);

-- Vacancy IDs are globally unique because they include the source prefix.
-- This lets applications use the contract's (user_id, vacancy_id) key.
ALTER TABLE applications
    DROP CONSTRAINT applications_user_id_source_vacancy_id_key;

UPDATE applications
SET vacancy_id = source::TEXT || ':' || vacancy_id
WHERE vacancy_id NOT LIKE source::TEXT || ':%';

ALTER TABLE applications
    ADD CONSTRAINT applications_user_id_vacancy_id_key UNIQUE (user_id, vacancy_id);
