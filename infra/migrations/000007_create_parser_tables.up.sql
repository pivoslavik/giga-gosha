CREATE TABLE vacancies (
    source platform_source NOT NULL,
    vacancy_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    published_at TIMESTAMPTZ,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (source, vacancy_id)
);

CREATE INDEX vacancies_published_at ON vacancies(published_at DESC);

CREATE TABLE parser_checkpoints (
    source platform_source NOT NULL,
    query TEXT NOT NULL,
    last_checked_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (source, query)
);

CREATE TABLE matching_outbox (
    event_id UUID NOT NULL UNIQUE,
    source platform_source NOT NULL,
    vacancy_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    published_at TIMESTAMPTZ,
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    claim_token UUID,
    lease_until TIMESTAMPTZ,
    last_error TEXT,
    PRIMARY KEY (source, vacancy_id),
    FOREIGN KEY (source, vacancy_id)
        REFERENCES vacancies(source, vacancy_id) ON DELETE CASCADE
);

CREATE INDEX matching_outbox_pending
    ON matching_outbox(created_at)
    WHERE published_at IS NULL;
