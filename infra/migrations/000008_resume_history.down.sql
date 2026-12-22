DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM resume_to_user AS link
        JOIN applications AS application
          ON application.resume_id = link.resume_id
        WHERE NOT link.is_active
          AND application.status IN (
              'ready', 'queued', 'sending', 'awaiting_user', 'unknown'
          )
    ) THEN
        RAISE EXCEPTION
            'Cannot drop resume history while unfinished applications reference it';
    END IF;
END $$;

DELETE FROM resume_to_user WHERE is_active = FALSE;
DROP INDEX IF EXISTS idx_resume_to_user_history;
DROP INDEX IF EXISTS uq_resume_to_user_active_platform_idx;
ALTER TABLE resume_to_user DROP COLUMN is_active;
ALTER TABLE resume_to_user
    ADD CONSTRAINT uq_resume_to_user_platform UNIQUE (user_id, source);
