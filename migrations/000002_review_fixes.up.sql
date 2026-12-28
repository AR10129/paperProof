-- Hardening of the first schema.
--
-- 1. SECURITY DEFINER functions: pin search_path with pg_temp LAST and
--    schema-qualify every table, so a caller's temp tables can never shadow
--    public.jobs / public.api_keys inside a superuser-owned function.
-- 2. Reaper: when a job is dead-lettered, fail its document too (otherwise the
--    document stays in a processing status forever).
-- 3. Dedupe ignores soft-deleted documents: uniqueness only among live rows.

CREATE OR REPLACE FUNCTION auth_api_key(p_prefix text)
RETURNS TABLE (id text, tenant_id text, key_hash bytea, rate_limit_per_min int, revoked_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT k.id, k.tenant_id, k.key_hash, k.rate_limit_per_min, k.revoked_at
  FROM public.api_keys k WHERE k.prefix = p_prefix;
$$;

CREATE OR REPLACE FUNCTION claim_job(p_worker text, p_types text[])
RETURNS SETOF public.jobs
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  UPDATE public.jobs
     SET status = 'running',
         locked_by = p_worker,
         locked_at = now(),
         attempts = attempts + 1,
         started_at = now(),
         finished_at = NULL
   WHERE id = (
     SELECT id FROM public.jobs
      WHERE status = 'queued' AND run_after <= now() AND type = ANY (p_types)
      ORDER BY priority DESC, run_after, id
      FOR UPDATE SKIP LOCKED
      LIMIT 1)
  RETURNING *;
$$;

CREATE OR REPLACE FUNCTION reap_expired_jobs()
RETURNS int
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE n int;
BEGIN
  WITH reaped AS (
    UPDATE public.jobs
       SET status = CASE WHEN attempts >= max_attempts THEN 'dead' ELSE 'queued' END,
           locked_by = NULL,
           locked_at = NULL,
           run_after = now(),
           finished_at = CASE WHEN attempts >= max_attempts THEN now() END,
           error = jsonb_build_object(
             'code', 'lease_expired',
             'message', CASE WHEN attempts >= max_attempts
                          THEN format('worker lease expired on all %s attempts; giving up', attempts)
                          ELSE 'worker lease expired; job re-queued' END,
             'retryable', attempts < max_attempts)
     WHERE status = 'running'
       AND locked_at + make_interval(secs => lease_seconds) < now()
    RETURNING id, type, status, document_id, attempts
  ), failed_docs AS (
    UPDATE public.documents d
       SET status = 'failed_stage',
           status_reason = format('%s: lease_expired: worker lost the job on all %s attempts '
                                  '(crash, OOM or timeout)', r.type, r.attempts),
           updated_at = now()
      FROM reaped r
     WHERE r.status = 'dead' AND d.id = r.document_id
    RETURNING d.id
  )
  SELECT count(*) INTO n FROM reaped;
  RETURN n;
END
$$;

REVOKE ALL ON FUNCTION auth_api_key(text), claim_job(text, text[]), reap_expired_jobs() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_api_key(text), claim_job(text, text[]), reap_expired_jobs() TO pp_app;

ALTER TABLE documents DROP CONSTRAINT documents_tenant_id_sha256_key;
CREATE UNIQUE INDEX documents_tenant_sha256_live_idx ON documents (tenant_id, sha256) WHERE deleted_at IS NULL;
