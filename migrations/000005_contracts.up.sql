-- M6: where in a contract a value is from, and the parts the file consists of (ADR-0023).
ALTER TABLE extractions ADD COLUMN origin jsonb;
ALTER TABLE sub_documents ADD COLUMN structure jsonb NOT NULL DEFAULT '[]';
