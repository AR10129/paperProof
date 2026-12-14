-- M8: searchable passages and questions (ADR-0010, ADR-0025).

CREATE EXTENSION IF NOT EXISTS vector;

ALTER TABLE documents
  -- Null until the document is classified. Search is a side path: it never changes documents.status.
  ADD COLUMN index_status text CHECK (index_status IN ('pending', 'ready', 'failed')),
  ADD COLUMN index_version text;

-- ---------------------------------------------------------------- chunks
CREATE TABLE chunks (
  id               text PRIMARY KEY,
  tenant_id        text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  document_id      text NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  sub_document_id  text NOT NULL REFERENCES sub_documents(id) ON DELETE CASCADE,
  chunk_no         int NOT NULL,
  kind             text NOT NULL CHECK (kind IN ('text', 'table')),
  part             text NOT NULL DEFAULT '',  -- heading of the exhibit or amendment it is in
  section_path     text[] NOT NULL DEFAULT '{}',
  pages            int[] NOT NULL,
  text             text NOT NULL,
  pieces           jsonb NOT NULL,  -- [{block_id, page, bbox, start, end}]: where each character is printed
  embedding        vector(384) NOT NULL,
  tsv              tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED,
  UNIQUE (sub_document_id, chunk_no)
);
-- No HNSW index: every search is filtered by tenant first, and an approximate index finds its
-- neighbours before the filter. An exact scan of one tenant is fast enough until it has ~100k passages.
CREATE INDEX chunks_document_idx ON chunks (tenant_id, document_id);
CREATE INDEX chunks_tsv_idx ON chunks USING gin (tsv);

-- ---------------------------------------------------------------- questions
CREATE TABLE questions (
  id           text PRIMARY KEY,
  tenant_id    text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  actor_type   text NOT NULL CHECK (actor_type IN ('user', 'api_key')),
  actor_id     text NOT NULL,
  question     text NOT NULL CHECK (length(question) BETWEEN 1 AND 500),
  scope        jsonb NOT NULL DEFAULT '{}',  -- document_ids, doc_type, counterparty, date_from, date_to
  status       text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'answered', 'not_found', 'failed')),
  answer       text,
  versions     jsonb NOT NULL DEFAULT '{}',
  created_at   timestamptz NOT NULL DEFAULT now(),
  finished_at  timestamptz
);
CREATE INDEX questions_tenant_idx ON questions (tenant_id, created_at DESC);

-- A citation holds text of its document, so it goes when the document goes.
CREATE TABLE citations (
  question_id  text NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
  citation_no  int NOT NULL,
  tenant_id    text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  document_id  text NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  sub_document_id text NOT NULL REFERENCES sub_documents(id) ON DELETE CASCADE,
  quote        text NOT NULL,
  highlight    text,  -- the short answer, a part of the quote
  part         text NOT NULL DEFAULT '',
  section_path text[] NOT NULL DEFAULT '{}',
  places       jsonb NOT NULL,  -- [{block_id, page, bbox}]
  score        real NOT NULL,
  PRIMARY KEY (question_id, citation_no)
);
CREATE INDEX citations_document_idx ON citations (document_id);

-- ---------------------------------------------------------------- failures
-- `index` and `qa` jobs have no document_id of their own (it is in their input), so nothing that
-- handles a failed job can fail the document. What they did fail is marked here, whether the stage
-- gave up or the reaper found a dead worker.
CREATE FUNCTION side_job_failed() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF NEW.type = 'qa' THEN
    UPDATE public.questions SET status = 'failed', finished_at = now()
     WHERE id = NEW.input ->> 'question_id' AND tenant_id = NEW.tenant_id AND status = 'pending';
  ELSE
    UPDATE public.documents SET index_status = 'failed'
     WHERE id = NEW.input ->> 'document_id' AND tenant_id = NEW.tenant_id AND index_status = 'pending';
  END IF;
  RETURN NULL;
END
$$;
CREATE TRIGGER side_job_failed_trg AFTER UPDATE OF status ON jobs
  FOR EACH ROW WHEN (NEW.type IN ('index', 'qa') AND NEW.status IN ('failed', 'dead'))
  EXECUTE FUNCTION side_job_failed();

-- ---------------------------------------------------------------- RLS and grants
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['chunks', 'questions', 'citations']
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_setting(''app.tenant_id'', true)) '
      'WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true))', t);
  END LOOP;
END
$$;
GRANT SELECT, INSERT, DELETE ON chunks TO pp_app;
GRANT SELECT, INSERT, UPDATE ON questions TO pp_app;
GRANT SELECT, INSERT, DELETE ON citations TO pp_app;
