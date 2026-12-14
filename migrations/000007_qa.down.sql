DELETE FROM jobs WHERE type IN ('index', 'qa');
DROP TRIGGER side_job_failed_trg ON jobs;
DROP FUNCTION side_job_failed();
DROP TABLE citations;
DROP TABLE questions;
DROP TABLE chunks;
ALTER TABLE documents DROP COLUMN index_status, DROP COLUMN index_version;
