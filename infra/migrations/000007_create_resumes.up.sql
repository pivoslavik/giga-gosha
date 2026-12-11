CREATE TABLE resume (
    resume_id TEXT PRIMARY KEY,
    title TEXT NOT NULL CHECK (btrim(title) <> ''),
    text TEXT NOT NULL,
    last_position_title TEXT,
    external_resume_id TEXT
);

CREATE TABLE resume_to_user (
    resume_id TEXT PRIMARY KEY REFERENCES resume(resume_id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source platform_source NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_resume_to_user_platform UNIQUE (user_id, source)
);

CREATE INDEX idx_resume_to_user_user_id ON resume_to_user (user_id);
