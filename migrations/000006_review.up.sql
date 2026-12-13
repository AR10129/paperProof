-- M7: confidence, routing, human review, sessions, webhooks (ADR-0009, ADR-0024).

-- ---------------------------------------------------------------- routing
ALTER TABLE sub_documents DROP CONSTRAINT sub_documents_status_check;
ALTER TABLE sub_documents
  ADD CONSTRAINT sub_documents_status_check
    CHECK (status IN ('classified', 'validated', 'needs_review', 'finalized')),
  -- Why a person must sign off the document as a whole ('{}': nobody must).
  ADD COLUMN sign_off_reasons text[] NOT NULL DEFAULT '{}',
  ADD COLUMN signed_off_by text,
  ADD COLUMN signed_off_at timestamptz;

ALTER TABLE extractions
  ADD COLUMN confidence_features jsonb,
  ADD COLUMN route text CHECK (route IN ('auto_accepted', 'needs_review')),
  ADD COLUMN review_reasons text[] NOT NULL DEFAULT '{}',
  -- Set when the field is settled. value and raw_value stay what the pipeline said.
  ADD COLUMN final_value jsonb,
  ADD COLUMN final_source text CHECK (final_source IN ('pipeline', 'human'));
CREATE INDEX extractions_open_idx ON extractions (sub_document_id)
  WHERE route = 'needs_review' AND final_source IS NULL;
CREATE INDEX sub_documents_queue_idx ON sub_documents (tenant_id, created_at, id) WHERE status = 'needs_review';

-- ---------------------------------------------------------------- reviews (append-only)
CREATE TABLE reviews (
  id                  text PRIMARY KEY,
  tenant_id           text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  extraction_id       text NOT NULL REFERENCES extractions(id) ON DELETE CASCADE,
  reviewer_type       text NOT NULL CHECK (reviewer_type IN ('user', 'api_key')),
  reviewer_id         text NOT NULL,
  action              text NOT NULL CHECK (action IN ('accept', 'edit', 'not_present')),
  before              jsonb,
  after               jsonb,
  extraction_version  int NOT NULL,
  created_at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX reviews_extraction_idx ON reviews (extraction_id, created_at DESC, id DESC);

-- ---------------------------------------------------------------- eval cases
-- Labels that people made while reviewing. doc_ref is the sub-document.
CREATE TABLE eval_cases (
  id            text PRIMARY KEY,
  tenant_id     text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  document_id   text REFERENCES documents(id) ON DELETE CASCADE,
  doc_ref       text NOT NULL,
  source        text NOT NULL,
  doc_type      text NOT NULL,
  split         text NOT NULL DEFAULT 'dev',
  ground_truth  jsonb NOT NULL,
  meta          jsonb NOT NULL DEFAULT '{}',
  verified_by   text,
  verified_at   timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, doc_ref)
);

-- ---------------------------------------------------------------- sessions
CREATE TABLE sessions (
  token_hash  bytea PRIMARY KEY,
  tenant_id   text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  user_id     text NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at  timestamptz NOT NULL DEFAULT now(),
  expires_at  timestamptz NOT NULL
);
CREATE INDEX sessions_user_idx ON sessions (user_id);

-- ---------------------------------------------------------------- webhooks
CREATE TABLE webhook_endpoints (
  id          text PRIMARY KEY,
  tenant_id   text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  url         text NOT NULL,
  secret_enc  bytea NOT NULL,  -- AES-256-GCM, key in the api's environment
  active      boolean NOT NULL DEFAULT true,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX webhook_endpoints_tenant_idx ON webhook_endpoints (tenant_id);

CREATE TABLE webhook_deliveries (
  id               text PRIMARY KEY,
  tenant_id        text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  endpoint_id      text NOT NULL REFERENCES webhook_endpoints(id) ON DELETE CASCADE,
  document_id      text REFERENCES documents(id) ON DELETE CASCADE,
  event            text NOT NULL,
  payload          jsonb NOT NULL,
  status           text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'delivered', 'dead')),
  attempts         int NOT NULL DEFAULT 0,
  next_attempt_at  timestamptz NOT NULL DEFAULT now(),
  last_status      int,   -- HTTP status of the last answer, null when there was none
  last_error       text,
  created_at       timestamptz NOT NULL DEFAULT now(),
  delivered_at     timestamptz,
  UNIQUE (endpoint_id, document_id, event)
);
CREATE INDEX webhook_deliveries_due_idx ON webhook_deliveries (next_attempt_at) WHERE status = 'pending';
CREATE INDEX webhook_deliveries_endpoint_idx ON webhook_deliveries (endpoint_id, created_at DESC);

-- ---------------------------------------------------------------- RLS and grants
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['reviews', 'eval_cases', 'sessions', 'webhook_endpoints', 'webhook_deliveries']
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_setting(''app.tenant_id'', true)) '
      'WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true))', t);
  END LOOP;
END
$$;
GRANT SELECT, INSERT ON reviews TO pp_app;
GRANT SELECT, INSERT, UPDATE ON eval_cases TO pp_app;
GRANT SELECT, INSERT, DELETE ON sessions TO pp_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON webhook_endpoints TO pp_app;
GRANT SELECT, INSERT, UPDATE ON webhook_deliveries TO pp_app;

-- ---------------------------------------------------------------- finishing a document
-- Called by the worker after routing and by the api after each review, inside their transaction.
-- It runs with the caller's rights, so RLS applies. The row lock makes two reviewers who settle
-- the last two fields at the same moment finish one after the other.
CREATE FUNCTION finish_document(p_document text) RETURNS boolean
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
  d public.documents;
BEGIN
  SELECT * INTO d FROM public.documents WHERE id = p_document FOR UPDATE;
  IF NOT FOUND OR d.status NOT IN ('scoring', 'needs_review') THEN
    RETURN false;
  END IF;

  WITH done AS (
    UPDATE public.sub_documents s SET status = 'finalized', updated_at = now()
     WHERE s.document_id = p_document AND s.status = 'needs_review'
       AND (s.sign_off_reasons = '{}' OR s.signed_off_at IS NOT NULL)
       AND NOT EXISTS (SELECT 1 FROM public.extractions e WHERE e.sub_document_id = s.id
                        AND e.route = 'needs_review' AND e.final_source IS NULL)
    RETURNING s.*
  ), seen AS (  -- the newest review of each field
    SELECT DISTINCT ON (e.id) done.id AS sub_id, e.field, e.value, e.final_value, r.action, r.reviewer_id
      FROM done JOIN public.extractions e ON e.sub_document_id = done.id
                JOIN public.reviews r ON r.extraction_id = e.id
     ORDER BY e.id, r.created_at DESC, r.id DESC
  ), cases AS (
    SELECT sub_id,
           jsonb_object_agg(field, final_value) AS truth,
           jsonb_object_agg(field, value) AS predicted,
           jsonb_agg(field ORDER BY field) FILTER (WHERE action <> 'accept') AS corrected,
           string_agg(DISTINCT reviewer_id, ', ') AS reviewers
      FROM seen GROUP BY sub_id
  )
  -- Only fields a person looked at are labels; a document nobody corrected teaches nothing new.
  INSERT INTO public.eval_cases (id, tenant_id, document_id, doc_ref, source, doc_type, ground_truth, meta,
                                 verified_by, verified_at)
  SELECT 'evc_' || replace(gen_random_uuid()::text, '-', ''), done.tenant_id, p_document, done.id,
         'human_correction', done.doc_type, jsonb_build_object('fields', c.truth),
         jsonb_build_object('predicted', c.predicted, 'corrected', c.corrected, 'versions', done.versions,
                            'page_start', done.page_start, 'page_end', done.page_end),
         c.reviewers, now()
    FROM cases c JOIN done ON done.id = c.sub_id
   WHERE c.corrected IS NOT NULL
  ON CONFLICT (tenant_id, doc_ref) DO UPDATE
     SET ground_truth = EXCLUDED.ground_truth, meta = EXCLUDED.meta,
         verified_by = EXCLUDED.verified_by, verified_at = EXCLUDED.verified_at;

  IF EXISTS (SELECT 1 FROM public.sub_documents WHERE document_id = p_document AND status <> 'finalized') THEN
    UPDATE public.documents SET status = 'needs_review', updated_at = now()
     WHERE id = p_document AND status <> 'needs_review';
    RETURN false;
  END IF;

  UPDATE public.documents SET status = 'finalized', finalized_at = now(), updated_at = now()
   WHERE id = p_document;
  INSERT INTO public.audit_log (tenant_id, actor_type, actor_id, action, target_type, target_id)
  VALUES (d.tenant_id, 'system', 'finish_document', 'document.finalized', 'document', p_document);
  -- No extracted values: the receiver fetches the result with its own key.
  INSERT INTO public.webhook_deliveries (id, tenant_id, endpoint_id, document_id, event, payload)
  SELECT 'whd_' || replace(gen_random_uuid()::text, '-', ''), d.tenant_id, w.id, p_document,
         'document.finalized',
         jsonb_build_object('event', 'document.finalized', 'document_id', p_document,
                            'finalized_at', now(), 'result_path', '/v1/documents/' || p_document || '/result')
    FROM public.webhook_endpoints w WHERE w.active
  ON CONFLICT DO NOTHING;
  RETURN true;
END
$$;

-- ---------------------------------------------------------------- privileged functions
-- As in 000002: narrow SECURITY DEFINER functions for what happens before the tenant is known.
DROP FUNCTION auth_api_key(text);
CREATE FUNCTION auth_api_key(p_prefix text)
RETURNS TABLE (id text, tenant_id text, key_hash bytea, scopes text[], rate_limit_per_min int, revoked_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT k.id, k.tenant_id, k.key_hash, k.scopes, k.rate_limit_per_min, k.revoked_at
  FROM public.api_keys k WHERE k.prefix = p_prefix;
$$;

-- An e-mail address is unique per tenant only, so a login can match more than one user.
CREATE FUNCTION auth_users_by_email(p_email text)
RETURNS TABLE (id text, tenant_id text, password_hash text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT u.id, u.tenant_id, u.password_hash FROM public.users u
   WHERE u.email = p_email::public.citext AND u.disabled_at IS NULL ORDER BY u.id LIMIT 5;
$$;

CREATE FUNCTION auth_session(p_token_hash bytea)
RETURNS TABLE (user_id text, tenant_id text, role text, email text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT u.id, u.tenant_id, u.role, u.email::text
    FROM public.sessions s JOIN public.users u ON u.id = s.user_id
   WHERE s.token_hash = p_token_hash AND s.expires_at > now() AND u.disabled_at IS NULL;
$$;

-- Take deliveries that are due, for any tenant. next_attempt_at moves past the lease, so an api
-- that dies while sending does not lose the delivery: it is sent again (at least once).
CREATE FUNCTION claim_webhook_deliveries(p_limit int, p_lease_seconds int)
RETURNS TABLE (id text, tenant_id text, endpoint_id text, payload jsonb, attempts int, created_at timestamptz,
               url text, secret_enc bytea)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  WITH due AS (
    SELECT w.id FROM public.webhook_deliveries w JOIN public.webhook_endpoints e ON e.id = w.endpoint_id
     WHERE w.status = 'pending' AND w.next_attempt_at <= now() AND e.active
     ORDER BY w.next_attempt_at LIMIT p_limit FOR UPDATE OF w SKIP LOCKED
  ), taken AS (
    UPDATE public.webhook_deliveries w
       SET attempts = w.attempts + 1, next_attempt_at = now() + make_interval(secs => p_lease_seconds)
      FROM due WHERE w.id = due.id RETURNING w.*
  )
  SELECT t.id, t.tenant_id, t.endpoint_id, t.payload, t.attempts, t.created_at, e.url, e.secret_enc
    FROM taken t JOIN public.webhook_endpoints e ON e.id = t.endpoint_id;
$$;

REVOKE ALL ON FUNCTION auth_api_key(text), auth_users_by_email(text), auth_session(bytea),
  claim_webhook_deliveries(int, int), finish_document(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_api_key(text), auth_users_by_email(text), auth_session(bytea),
  claim_webhook_deliveries(int, int), finish_document(text) TO pp_app;
