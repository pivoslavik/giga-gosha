DROP INDEX IF EXISTS idx_applications_confirmed_auto;
ALTER TABLE applications DROP COLUMN IF EXISTS mode;
DROP TYPE IF EXISTS application_mode;
