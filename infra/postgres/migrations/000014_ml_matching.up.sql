CREATE TABLE index_counter (
    id BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (id),
    cursor BIGINT NOT NULL DEFAULT 0 CHECK (cursor >= 0)
);
INSERT INTO index_counter DEFAULT VALUES;

CREATE TABLE vacancy_index (
    vacancy_id TEXT PRIMARY KEY,
    vacancy_revision INTEGER NOT NULL CHECK (vacancy_revision > 0),
    source platform_source NOT NULL,
    title TEXT NOT NULL,
    published_at TIMESTAMPTZ,
    city TEXT,
    work_format TEXT,
    schedule TEXT,
    specializations TEXT[] NOT NULL,
    responsibilities_hash TEXT NOT NULL,
    embedding REAL[] NOT NULL,
    embedding_model TEXT NOT NULL,
    index_cursor BIGINT NOT NULL UNIQUE,
    indexed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX vacancy_index_published ON vacancy_index (published_at);

CREATE TABLE resume_embeddings (
    resume_id TEXT PRIMARY KEY REFERENCES resume ON DELETE CASCADE,
    embedding_model TEXT NOT NULL,
    embedding REAL[] NOT NULL
);

CREATE TABLE matching_results (
    job_id TEXT PRIMARY KEY,
    event_id UUID UNIQUE NOT NULL,
    user_id BIGINT NOT NULL REFERENCES users ON DELETE CASCADE,
    settings_revision INTEGER NOT NULL,
    index_cursor BIGINT NOT NULL,
    items JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    published_at TIMESTAMPTZ
);
CREATE INDEX matching_results_pending ON matching_results (created_at) WHERE published_at IS NULL;

CREATE TABLE matching_state (
    user_id BIGINT PRIMARY KEY REFERENCES users ON DELETE CASCADE,
    index_cursor BIGINT,
    settings_revision INTEGER,
    resume_ids_by_source JSONB,
    last_requested_at TIMESTAMPTZ,
    pending_job_id TEXT UNIQUE,
    pending_job_payload JSONB,
    pending_job_published_at TIMESTAMPTZ,
    CHECK ((pending_job_id IS NULL) = (pending_job_payload IS NULL))
);

-- Distinguish untouched matching suggestions from user-created applications.
ALTER TABLE applications ADD COLUMN matching_job_id TEXT;
