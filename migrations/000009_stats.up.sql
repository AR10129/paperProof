-- M10: what is waiting right now, for the dashboards. Counts over all tenants, and nothing else:
-- no tenant, no document, no text.
CREATE FUNCTION service_stats() RETURNS TABLE (metric text, label text, value float8)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT 'jobs_' || status, type, count(*)::float8 FROM public.jobs
   WHERE status IN ('queued', 'running') GROUP BY status, type
  UNION ALL
  SELECT 'oldest_job_seconds', type, extract(epoch FROM now() - min(run_after))::float8 FROM public.jobs
   WHERE status = 'queued' AND run_after <= now() GROUP BY type
  UNION ALL
  SELECT 'documents_in_review', '', count(*)::float8 FROM public.documents
   WHERE status = 'needs_review' AND deleted_at IS NULL
  UNION ALL
  SELECT 'webhooks_waiting', '', count(*)::float8 FROM public.webhook_deliveries WHERE status = 'pending'
$$;
REVOKE ALL ON FUNCTION service_stats() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION service_stats() TO pp_app;
