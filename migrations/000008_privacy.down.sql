DROP TRIGGER IF EXISTS job_of_deleted_document_trg ON jobs;
DROP FUNCTION IF EXISTS job_of_deleted_document();
DROP FUNCTION IF EXISTS expire_documents(int);
DROP FUNCTION IF EXISTS purge_document(text);
DROP FUNCTION IF EXISTS delete_document(text, text, text, text, inet);
DROP INDEX IF EXISTS documents_live_created_idx;
ALTER TABLE tenant_settings DROP CONSTRAINT IF EXISTS retention_days_max;
