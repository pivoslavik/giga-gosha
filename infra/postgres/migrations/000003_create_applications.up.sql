CREATE TYPE application_status AS ENUM (
    'ready', 'queued', 'sending', 'awaiting_user',
    'sent', 'rejected', 'unknown'
);

CREATE TYPE application_attempt_status AS ENUM (
    'queued', 'sending', 'awaiting_user',
    'sent', 'rejected', 'unknown', 'failed'
);

CREATE TABLE applications (
    application_id UUID PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source platform_source NOT NULL,
    vacancy_id TEXT NOT NULL,
    resume_id TEXT NOT NULL,
    score DOUBLE PRECISION,
    status application_status NOT NULL DEFAULT 'ready',
    cover_letter TEXT,
    questions JSONB NOT NULL DEFAULT '[]'::jsonb,
    answers JSONB NOT NULL DEFAULT '{}'::jsonb,
    external_application_id TEXT,
    sent_at TIMESTAMPTZ,
    UNIQUE (user_id, source, vacancy_id)
);

CREATE TABLE application_attempts (
    dispatch_id UUID PRIMARY KEY,
    application_id UUID NOT NULL
        REFERENCES applications(application_id) ON DELETE CASCADE,
    status application_attempt_status NOT NULL DEFAULT 'queued',
    reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    received_at TIMESTAMPTZ,
    lease_until TIMESTAMPTZ,
    claim_token UUID,
    platform_call_started_at TIMESTAMPTZ
);

CREATE TABLE application_outbox (
    dispatch_id UUID PRIMARY KEY
        REFERENCES application_attempts(dispatch_id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    published_at TIMESTAMPTZ
);
