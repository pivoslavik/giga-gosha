ALTER TABLE applications
    DROP CONSTRAINT applications_user_id_vacancy_id_key;

UPDATE applications
SET vacancy_id = substring(vacancy_id FROM length(source::TEXT) + 2)
WHERE vacancy_id LIKE source::TEXT || ':%';

ALTER TABLE applications
    ADD CONSTRAINT applications_user_id_source_vacancy_id_key
    UNIQUE (user_id, source, vacancy_id);

DROP TABLE parser_checkpoints;
DROP TABLE vacancies;
