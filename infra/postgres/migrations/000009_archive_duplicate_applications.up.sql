-- Keep historical rows and their foreign keys intact. Only the canonical
-- application participates in registration, dispatch and notifications.
ALTER TABLE applications
    ALTER COLUMN vacancy_id DROP NOT NULL,
    ADD COLUMN duplicate_of UUID REFERENCES applications(application_id),
    ADD COLUMN original_vacancy_id TEXT,
    ADD CONSTRAINT applications_canonical_or_archived CHECK (
        (duplicate_of IS NULL AND vacancy_id IS NOT NULL) OR
        (duplicate_of IS NOT NULL AND vacancy_id IS NULL
          AND original_vacancy_id IS NOT NULL AND duplicate_of <> application_id)
    );

WITH ranked AS (
    SELECT application_id,
        first_value(application_id) OVER (
            PARTITION BY user_id, source,
                CASE WHEN vacancy_id LIKE source::text || ':%' THEN vacancy_id
                     ELSE source::text || ':' || vacancy_id END
            ORDER BY CASE status
                WHEN 'sent' THEN 1 WHEN 'unknown' THEN 2 WHEN 'sending' THEN 3
                WHEN 'awaiting_user' THEN 4 WHEN 'rejected' THEN 5
                WHEN 'queued' THEN 6 ELSE 7 END,
                sent_at DESC NULLS LAST, application_id
        ) AS canonical_id
    FROM applications
)
UPDATE applications AS a
SET duplicate_of = r.canonical_id, original_vacancy_id = a.vacancy_id, vacancy_id = NULL
FROM ranked AS r
WHERE a.application_id = r.application_id AND r.application_id <> r.canonical_id;
