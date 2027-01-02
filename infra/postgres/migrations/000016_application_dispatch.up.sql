-- Hourly selection requires a matching job. A directly registered application
-- can only continue an explicit manual attempt after user input.
CREATE VIEW dispatch_candidates AS
SELECT a.application_id, a.user_id, u.telegram_id, a.matching_job_id,
       a.status, a.score, a.source, v.title, v.url, v.published_at,
       r.title AS resume_title, (a.matching_job_id IS NOT NULL AND s.auto_apply_enabled) AS auto_apply_enabled,
       t.dispatch_id AS previous_dispatch_id, t.requested_mode,
       t.platform_call_started_at, t.reason
FROM applications a
JOIN users u ON u.id = a.user_id
LEFT JOIN user_settings s ON s.user_id = a.user_id
LEFT JOIN matching_results m ON m.job_id = a.matching_job_id AND m.user_id = a.user_id
    AND m.settings_revision = s.settings_revision
LEFT JOIN matching_state ms ON ms.user_id = a.user_id AND ms.settings_revision = s.settings_revision
JOIN vacancies v ON v.vacancy_id = a.vacancy_id AND v.source = a.source
    AND v.revision = a.vacancy_revision
JOIN resume_to_user l ON l.user_id = a.user_id AND l.source = a.source
    AND l.resume_id = a.resume_id AND l.is_active
JOIN resume r ON r.resume_id = l.resume_id
LEFT JOIN LATERAL (
    SELECT dispatch_id, requested_mode, platform_call_started_at, reason
    FROM application_attempts WHERE application_id = a.application_id
    ORDER BY created_at DESC, dispatch_id DESC LIMIT 1
) t ON TRUE
WHERE a.duplicate_of IS NULL AND (
    (a.matching_job_id IS NULL AND a.status='awaiting_user' AND t.requested_mode='manual')
    OR (m.job_id IS NOT NULL AND cardinality(s.specializations) > 0
    AND (NOT s.auto_apply_enabled OR btrim(s.city) <> '')
    AND jsonb_strip_nulls(ms.resume_ids_by_source) = (
        SELECT jsonb_object_agg(link.source, link.resume_id)
        FROM resume_to_user link WHERE link.user_id = a.user_id AND link.is_active
    ))
);

CREATE TABLE bot_dispatch_hours (hour_start TIMESTAMPTZ PRIMARY KEY);

CREATE TABLE bot_application_dispatches (
    dispatch_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    application_id UUID NOT NULL REFERENCES applications ON DELETE CASCADE,
    matching_job_id TEXT,
    previous_dispatch_id UUID REFERENCES application_attempts ON DELETE CASCADE,
    mode application_mode NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('offer','offered','pending','accepted','skipped','cancelled')),
    retry_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    claim_token UUID,
    UNIQUE NULLS NOT DISTINCT (application_id, matching_job_id, previous_dispatch_id)
);

CREATE INDEX bot_dispatch_pending ON bot_application_dispatches(retry_at)
    WHERE state IN ('offer','pending');

CREATE TABLE application_question_prompts (
    user_id BIGINT NOT NULL REFERENCES users ON DELETE CASCADE,
    message_id BIGINT NOT NULL,
    dispatch_id UUID NOT NULL REFERENCES application_attempts ON DELETE CASCADE,
    question_id TEXT NOT NULL,
    PRIMARY KEY (user_id, message_id),
    UNIQUE (dispatch_id, question_id)
);
