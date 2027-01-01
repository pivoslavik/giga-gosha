-- The preceding rollback stripped the prefix from the canonical ID.
UPDATE applications a
SET vacancy_id = a.source::text || ':' || a.vacancy_id
FROM applications d
WHERE d.duplicate_of = a.application_id AND d.original_vacancy_id = a.vacancy_id;

UPDATE applications SET vacancy_id = original_vacancy_id, duplicate_of = NULL
WHERE duplicate_of IS NOT NULL;

ALTER TABLE applications
    DROP CONSTRAINT applications_canonical_or_archived,
    DROP COLUMN original_vacancy_id,
    DROP COLUMN duplicate_of,
    ALTER COLUMN vacancy_id SET NOT NULL;
