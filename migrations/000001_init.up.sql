-- M1 schema: tenancy, auth, documents, job queue, audit log.
-- Tables are owned by the migration role (superuser in dev). Application roles
-- (pp_api, pp_worker) are members of pp_app and are subject to RLS.

CREATE EXTENSION IF NOT EXISTS citext;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pp_app') THEN
    CREATE ROLE pp_app NOLOGIN;
  END IF;
END
$$;

-- ---------------------------------------------------------------- tenancy
CREATE TABLE tenants (
  id          text PRIMARY KEY,
  name        text NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE tenant_settings (
  tenant_id             text PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
  max_file_mb           int NOT NULL DEFAULT 50 CHECK (max_file_mb > 0),
  max_pages             int NOT NULL DEFAULT 500 CHECK (max_pages > 0),
  max_image_pixels      bigint NOT NULL DEFAULT 100000000 CHECK (max_image_pixels > 0),
  retention_days        int NOT NULL DEFAULT 30 CHECK (retention_days > 0),
  redaction_enabled     boolean NOT NULL DEFAULT false,
  review_threshold      numeric(4,3) CHECK (review_threshold BETWEEN 0 AND 1),
  llm_backend           text NOT NULL DEFAULT 'hosted' CHECK (llm_backend IN ('hosted', 'selfhost')),
  max_cost_usd_per_doc  numeric(10,4) NOT NULL DEFAULT 0.50,
  version               int NOT NULL DEFAULT 1
);

CREATE TABLE users (
  id             text PRIMARY KEY,
  tenant_id      text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  email          citext NOT NULL,
  password_hash  text NOT NULL,
  role           text NOT NULL CHECK (role IN ('admin', 'reviewer', 'viewer')),
  created_at     timestamptz NOT NULL DEFAULT now(),
  disabled_at    timestamptz,
  UNIQUE (tenant_id, email)
);

CREATE TABLE api_keys (
  id                  text PRIMARY KEY,
  tenant_id           text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  prefix              text NOT NULL UNIQUE,
  key_hash            bytea NOT NULL,
  name                text NOT NULL,
  scopes              text[] NOT NULL DEFAULT '{}',
  rate_limit_per_min  int NOT NULL DEFAULT 120 CHECK (rate_limit_per_min > 0),
  created_at          timestamptz NOT NULL DEFAULT now(),
  last_used_at        timestamptz,
  revoked_at          timestamptz
);
CREATE INDEX api_keys_tenant_idx ON api_keys (tenant_id);

-- ---------------------------------------------------------------- documents
CREATE TABLE documents (
  id                  text PRIMARY KEY,
  tenant_id           text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  sha256              text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
  original_filename   text NOT NULL,
  mime                text NOT NULL,
  size_bytes          bigint NOT NULL CHECK (size_bytes > 0),
  page_count          int,
  raw_key             text NOT NULL,
  normalized_pdf_key  text,
  ir_key              text,
  ir_version          text,
  status              text NOT NULL DEFAULT 'received',
  status_reason       text,
  language            text,
  cost_usd            numeric(12,6) NOT NULL DEFAULT 0,
  trace_id            text,
  batch_id            text,
  created_at          timestamptz NOT NULL DEFAULT now(),
  updated_at          timestamptz NOT NULL DEFAULT now(),
  finalized_at        timestamptz,
  deleted_at          timestamptz,
  UNIQUE (tenant_id, sha256)
);
CREATE INDEX documents_tenant_created_idx ON documents (tenant_id, created_at DESC);

-- ---------------------------------------------------------------- job queue
CREATE TABLE jobs (
  id               text PRIMARY KEY,
  tenant_id        text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  document_id      text REFERENCES documents(id) ON DELETE CASCADE,
  sub_document_id  text,
  type             text NOT NULL,
  status           text NOT NULL DEFAULT 'queued'
                     CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'dead', 'cancelled')),
  priority         smallint NOT NULL DEFAULT 0,
  run_after        timestamptz NOT NULL DEFAULT now(),
  attempts         int NOT NULL DEFAULT 0,
  max_attempts     int NOT NULL DEFAULT 5 CHECK (max_attempts > 0),
  locked_by        text,
  locked_at        timestamptz,
  lease_seconds    int NOT NULL DEFAULT 300 CHECK (lease_seconds > 0),
  idempotency_key  text NOT NULL UNIQUE,
  input            jsonb NOT NULL DEFAULT '{}',
  output           jsonb,
  error            jsonb,
  versions         jsonb NOT NULL DEFAULT '{}',
  traceparent      text,
  created_at       timestamptz NOT NULL DEFAULT now(),
  started_at       timestamptz,
  finished_at      timestamptz,
  duration_ms      int,
  cost_usd         numeric(12,6) NOT NULL DEFAULT 0
);
CREATE INDEX jobs_claim_idx ON jobs (priority DESC, run_after, id) WHERE status = 'queued';
CREATE INDEX jobs_running_idx ON jobs (locked_at) WHERE status = 'running';
CREATE INDEX jobs_document_idx ON jobs (document_id);

-- Wake workers on new or re-queued jobs.
CREATE FUNCTION jobs_notify() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.status = 'queued' THEN
    PERFORM pg_notify('jobs_queued', NEW.type);
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER jobs_notify_trg AFTER INSERT OR UPDATE OF status ON jobs
  FOR EACH ROW EXECUTE FUNCTION jobs_notify();

-- ---------------------------------------------------------------- audit log
CREATE TABLE audit_log (
  id           bigserial PRIMARY KEY,
  tenant_id    text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  actor_type   text NOT NULL CHECK (actor_type IN ('user', 'api_key', 'system')),
  actor_id     text NOT NULL,
  action       text NOT NULL,
  target_type  text NOT NULL,
  target_id    text NOT NULL,
  before       jsonb,
  after        jsonb,
  ip           inet,
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_log_tenant_idx ON audit_log (tenant_id, created_at DESC);

-- ---------------------------------------------------------------- RLS
-- current_setting(..., true) returns NULL when unset, so a session that forgot
-- to set the tenant sees nothing rather than everything.
ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenants FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON tenants
  USING (id = current_setting('app.tenant_id', true));

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['tenant_settings', 'users', 'api_keys', 'documents', 'jobs', 'audit_log']
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_setting(''app.tenant_id'', true)) '
      'WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true))', t);
  END LOOP;
END
$$;

-- ---------------------------------------------------------------- privileged functions
-- Cross-tenant operations the app roles need, exposed as narrow SECURITY DEFINER
-- functions instead of granting BYPASSRLS.

-- API-key lookup happens before the tenant is known.
CREATE FUNCTION auth_api_key(p_prefix text)
RETURNS TABLE (id text, tenant_id text, key_hash bytea, rate_limit_per_min int, revoked_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT k.id, k.tenant_id, k.key_hash, k.rate_limit_per_min, k.revoked_at
  FROM api_keys k WHERE k.prefix = p_prefix;
$$;

-- Claim the next runnable job of the given types (any tenant).
CREATE FUNCTION claim_job(p_worker text, p_types text[])
RETURNS SETOF jobs
LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
  UPDATE jobs
     SET status = 'running',
         locked_by = p_worker,
         locked_at = now(),
         attempts = attempts + 1,
         started_at = now(),
         finished_at = NULL
   WHERE id = (
     SELECT id FROM jobs
      WHERE status = 'queued' AND run_after <= now() AND type = ANY (p_types)
      ORDER BY priority DESC, run_after, id
      FOR UPDATE SKIP LOCKED
      LIMIT 1)
  RETURNING *;
$$;

-- Re-queue jobs whose lease expired (worker crash); dead-letter when out of attempts.
CREATE FUNCTION reap_expired_jobs()
RETURNS int
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE n int;
BEGIN
  UPDATE jobs
     SET status = CASE WHEN attempts >= max_attempts THEN 'dead' ELSE 'queued' END,
         locked_by = NULL,
         locked_at = NULL,
         run_after = now(),
         error = jsonb_build_object('code', 'lease_expired', 'message',
                   'worker lease expired; job re-queued', 'retryable', true)
   WHERE status = 'running'
     AND locked_at + make_interval(secs => lease_seconds) < now();
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END
$$;

REVOKE ALL ON FUNCTION auth_api_key(text), claim_job(text, text[]), reap_expired_jobs() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_api_key(text), claim_job(text, text[]), reap_expired_jobs() TO pp_app;

-- ---------------------------------------------------------------- grants
GRANT USAGE ON SCHEMA public TO pp_app;
GRANT SELECT ON tenants TO pp_app;
GRANT SELECT, INSERT, UPDATE ON tenant_settings, users, api_keys, documents, jobs TO pp_app;
-- audit_log is append-only for the app.
GRANT SELECT, INSERT ON audit_log TO pp_app;
GRANT USAGE ON SEQUENCE audit_log_id_seq TO pp_app;
