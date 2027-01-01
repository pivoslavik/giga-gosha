ALTER TABLE resume_to_user
    DROP CONSTRAINT uq_resume_to_user_platform;

ALTER TABLE resume_to_user
    ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT TRUE;

CREATE UNIQUE INDEX uq_resume_to_user_active_platform_idx
    ON resume_to_user (user_id, source)
    WHERE is_active;

CREATE INDEX idx_resume_to_user_history
    ON resume_to_user (user_id, source, created_at DESC);
