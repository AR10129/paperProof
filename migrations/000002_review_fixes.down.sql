DROP INDEX IF EXISTS documents_tenant_sha256_live_idx;
ALTER TABLE documents ADD CONSTRAINT documents_tenant_id_sha256_key UNIQUE (tenant_id, sha256);

CREATE OR REPLACE FUNCTION auth_api_key(p_prefix text)
RETURNS TABLE (id text, tenant_id text, key_hash bytea, rate_limit_per_min int, revoked_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT k.id, k.tenant_id, k.key_hash, k.rate_limit_per_min, k.revoked_at
  FROM api_keys k WHERE k.prefix = p_prefix;
$$;

CREATE OR REPLACE FUNCTION claim_job(p_worker text, p_types text[])
RETURNS SETOF jobs
LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
  UPDATE jobs
     SET status = 'running', locked_by = p_worker, locked_at = now(),
         attempts = attempts + 1, started_at = now(), finished_at = NULL
   WHERE id = (
     SELECT id FROM jobs
      WHERE status = 'queued' AND run_after <= now() AND type = ANY (p_types)
      ORDER BY priority DESC, run_after, id
      FOR UPDATE SKIP LOCKED
      LIMIT 1)
  RETURNING *;
$$;

CREATE OR REPLACE FUNCTION reap_expired_jobs()
RETURNS int
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE n int;
BEGIN
  UPDATE jobs
     SET status = CASE WHEN attempts >= max_attempts THEN 'dead' ELSE 'queued' END,
         locked_by = NULL, locked_at = NULL, run_after = now(),
         error = jsonb_build_object('code', 'lease_expired', 'message',
                   'worker lease expired; job re-queued', 'retryable', true)
   WHERE status = 'running'
     AND locked_at + make_interval(secs => lease_seconds) < now();
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END
$$;
