DROP FUNCTION claim_webhook_deliveries(int, int);
DROP FUNCTION auth_session(bytea);
DROP FUNCTION auth_users_by_email(text);
DROP FUNCTION finish_document(text);
DROP FUNCTION auth_api_key(text);
CREATE FUNCTION auth_api_key(p_prefix text)
RETURNS TABLE (id text, tenant_id text, key_hash bytea, rate_limit_per_min int, revoked_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT k.id, k.tenant_id, k.key_hash, k.rate_limit_per_min, k.revoked_at
  FROM public.api_keys k WHERE k.prefix = p_prefix;
$$;
REVOKE ALL ON FUNCTION auth_api_key(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_api_key(text) TO pp_app;

DROP TABLE webhook_deliveries;
DROP TABLE webhook_endpoints;
DROP TABLE sessions;
DROP TABLE eval_cases;
DROP TABLE reviews;

DROP INDEX sub_documents_queue_idx;
DROP INDEX extractions_open_idx;
ALTER TABLE extractions DROP COLUMN final_source, DROP COLUMN final_value, DROP COLUMN review_reasons,
  DROP COLUMN route, DROP COLUMN confidence_features;
UPDATE documents SET status = 'validated' WHERE status IN ('scoring', 'needs_review', 'finalized');
UPDATE sub_documents SET status = 'validated' WHERE status IN ('needs_review', 'finalized');
ALTER TABLE sub_documents DROP COLUMN signed_off_at, DROP COLUMN signed_off_by, DROP COLUMN sign_off_reasons,
  DROP CONSTRAINT sub_documents_status_check;
ALTER TABLE sub_documents ADD CONSTRAINT sub_documents_status_check CHECK (status IN ('classified', 'validated'));
