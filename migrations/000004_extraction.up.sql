-- M5: documents found inside a file, extracted fields, flags, LLM call log (DATA_MODEL).
CREATE TABLE sub_documents (
  id                  text PRIMARY KEY,
  tenant_id           text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  document_id         text NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  page_start          int  NOT NULL CHECK (page_start >= 1),
  page_end            int  NOT NULL CHECK (page_end >= page_start),
  doc_type            text NOT NULL CHECK (doc_type IN ('invoice', 'receipt', 'contract', 'other')),
  doc_type_confidence real NOT NULL CHECK (doc_type_confidence BETWEEN 0 AND 1),
  doc_type_source     text NOT NULL DEFAULT 'heuristic' CHECK (doc_type_source IN ('heuristic', 'llm', 'human')),
  status              text NOT NULL DEFAULT 'classified' CHECK (status IN ('classified', 'validated')),
  versions            jsonb NOT NULL DEFAULT '{}',
  version             int  NOT NULL DEFAULT 1,
  created_at          timestamptz NOT NULL DEFAULT now(),
  updated_at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX sub_documents_document_idx ON sub_documents (document_id, page_start);

CREATE TABLE extractions (
  id              text PRIMARY KEY,
  tenant_id       text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  sub_document_id text NOT NULL REFERENCES sub_documents(id) ON DELETE CASCADE,
  field           text NOT NULL,
  value           jsonb,             -- normalized
  raw_value       jsonb,             -- as printed
  status          text NOT NULL CHECK (status IN ('found', 'not_found', 'ambiguous')),
  confidence      real,              -- filled by score (M7)
  problems        text[] NOT NULL DEFAULT '{}',
  evidence        jsonb NOT NULL DEFAULT '[]',
  version         int  NOT NULL DEFAULT 1,
  created_at      timestamptz NOT NULL DEFAULT now(),
  UNIQUE (sub_document_id, field),
  -- "not found" never carries a value: a missing field must not look like an answer.
  CHECK (status <> 'not_found' OR value IS NULL)
);

CREATE TABLE line_items (
  sub_document_id text NOT NULL REFERENCES sub_documents(id) ON DELETE CASCADE,
  row_no          int  NOT NULL CHECK (row_no >= 1),
  tenant_id       text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  fields          jsonb NOT NULL,
  PRIMARY KEY (sub_document_id, row_no)
);

CREATE TABLE flags (
  id              text PRIMARY KEY,
  tenant_id       text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  sub_document_id text NOT NULL REFERENCES sub_documents(id) ON DELETE CASCADE,
  code            text NOT NULL,
  severity        text NOT NULL CHECK (severity IN ('low', 'medium', 'high')),
  message         text NOT NULL,
  fields          text[] NOT NULL DEFAULT '{}',
  evidence        jsonb NOT NULL DEFAULT '[]',
  source          text NOT NULL DEFAULT 'rule' CHECK (source IN ('rule', 'model')),
  rule_version    text NOT NULL,
  created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX flags_sub_document_idx ON flags (sub_document_id);

CREATE TABLE llm_calls (
  id             text PRIMARY KEY,
  tenant_id      text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  document_id    text REFERENCES documents(id) ON DELETE CASCADE,
  job_id         text,
  purpose        text NOT NULL,
  provider       text NOT NULL,
  model          text NOT NULL,
  model_version  text,
  prompt_version text NOT NULL,
  schema_version text NOT NULL,
  params         jsonb NOT NULL DEFAULT '{}',
  input_tokens   int,
  output_tokens  int,
  latency_ms     int NOT NULL,
  cost_usd       numeric(12,6) NOT NULL,
  stop_reason    text NOT NULL,
  request_hash   text NOT NULL,
  created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX llm_calls_document_idx ON llm_calls (document_id);

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['sub_documents', 'extractions', 'line_items', 'flags', 'llm_calls']
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_setting(''app.tenant_id'', true)) '
      'WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true))', t);
  END LOOP;
END
$$;

-- DELETE: a re-run replaces its own earlier output.
GRANT SELECT, INSERT, UPDATE, DELETE ON sub_documents, extractions, line_items, flags TO pp_app;
-- llm_calls is append-only for the app.
GRANT SELECT, INSERT ON llm_calls TO pp_app;
