CREATE TABLE browser_jobs (
    id UUID PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source platform_source NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('login', 'restore', 'check_auth', 'delete')),
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN (
        'queued', 'starting', 'ready', 'saved', 'checked', 'deleted',
        'cancelled', 'expired', 'failed', 'interrupted'
    )),
    message_id BIGINT NOT NULL,
    worker_id TEXT,
    attempt UUID,
    capability_hash TEXT,
    lease_until TIMESTAMPTZ,
    ready_url TEXT,
    error_code TEXT,
    cancel_requested BOOLEAN NOT NULL DEFAULT FALSE,
    revision BIGINT NOT NULL DEFAULT 0,
    notified_revision BIGINT NOT NULL DEFAULT -1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE UNIQUE INDEX browser_jobs_active_account ON browser_jobs(user_id, source)
    WHERE status IN ('queued', 'starting', 'ready');
CREATE UNIQUE INDEX browser_jobs_active_message ON browser_jobs(user_id, message_id)
    WHERE status IN ('queued', 'starting', 'ready');
CREATE UNIQUE INDEX browser_jobs_active_worker ON browser_jobs(worker_id)
    WHERE status IN ('starting', 'ready');
CREATE INDEX browser_jobs_queue ON browser_jobs(created_at) WHERE status = 'queued';
