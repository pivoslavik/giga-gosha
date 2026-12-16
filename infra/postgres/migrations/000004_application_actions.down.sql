DROP TABLE application_notification_outbox;
ALTER TABLE applications DROP COLUMN action;
ALTER TABLE applications DROP COLUMN vacancy_revision;
