-- M9: deleting documents, on request and after the retention period (ADR-0026).

-- ---------------------------------------------------------------- no work on deleted documents
-- A stage that was running when its document was deleted may still finish, and would queue the next
-- one; a failed or abandoned job would be queued again. All of them end here instead.
CREATE FUNCTION job_of_deleted_document() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF EXISTS (SELECT 1 FROM public.documents
              WHERE id = coalesce(NEW.document_id, NEW.input ->> 'document_id')
                AND tenant_id = NEW.tenant_id AND deleted_at IS NOT NULL) THEN
    NEW.status := 'cancelled';
    NEW.finished_at := now();
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER job_of_deleted_document_trg BEFORE INSERT OR UPDATE OF status ON jobs
  FOR EACH ROW WHEN (NEW.status = 'queued' AND NEW.type <> 'retention')
  EXECUTE FUNCTION job_of_deleted_document();

-- ---------------------------------------------------------------- step 1: gone for everybody
-- Runs with the caller's rights. From here on no query returns the document; a `retention` job then
-- removes its files and its text. False: there is no such document, or it is deleted already.
CREATE FUNCTION delete_document(p_document text, p_reason text, p_actor_type text, p_actor_id text, p_ip inet)
RETURNS boolean
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
  d public.documents;
BEGIN
  UPDATE public.documents SET deleted_at = now(), status = 'deleting', updated_at = now()
   WHERE id = p_document AND deleted_at IS NULL RETURNING * INTO d;
  IF NOT FOUND THEN
    RETURN false;
  END IF;
  UPDATE public.jobs SET status = 'cancelled', finished_at = now()
   WHERE tenant_id = d.tenant_id AND status = 'queued' AND type <> 'retention'
     AND (document_id = d.id OR input ->> 'document_id' = d.id);
  INSERT INTO public.jobs (id, tenant_id, type, idempotency_key, max_attempts, input)
  VALUES ('job_' || replace(gen_random_uuid()::text, '-', ''), d.tenant_id, 'retention', 'retention:' || d.id, 20,
          jsonb_build_object('document_id', d.id, 'raw_key', d.raw_key));
  INSERT INTO public.audit_log (tenant_id, actor_type, actor_id, action, target_type, target_id, after, ip)
  VALUES (d.tenant_id, p_actor_type, p_actor_id, 'document.delete', 'document', d.id,
          jsonb_build_object('reason', p_reason), p_ip);
  RETURN true;
END
$$;

-- ---------------------------------------------------------------- step 2: the text
-- Called by the retention job after the files are gone. What stays: that there was a document, when,
-- what it cost, and who did what to it. No word of it, not its name, not its hash.
CREATE FUNCTION purge_document(p_document text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
  t text := current_setting('app.tenant_id', true);
  parts text[];
BEGIN
  PERFORM 1 FROM public.documents
    WHERE id = p_document AND tenant_id = t AND deleted_at IS NOT NULL FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'document % is not deleted', p_document;
  END IF;
  SELECT array_agg(x) INTO parts FROM (
    SELECT p_document AS x
    UNION SELECT id FROM public.sub_documents WHERE document_id = p_document
    UNION SELECT e.id FROM public.extractions e JOIN public.sub_documents s ON s.id = e.sub_document_id
           WHERE s.document_id = p_document) ids;
  UPDATE public.audit_log SET before = NULL, after = NULL
   WHERE tenant_id = t AND target_id = ANY (parts) AND action <> 'document.delete';
  DELETE FROM public.eval_cases WHERE document_id = p_document;
  -- An answer is a quote, and a question to one document often repeats what it says.
  DELETE FROM public.questions q WHERE q.tenant_id = t AND (
    EXISTS (SELECT 1 FROM public.citations c WHERE c.question_id = q.id AND c.document_id = p_document)
    OR coalesce(q.scope -> 'document_ids' ? p_document, false));
  DELETE FROM public.webhook_deliveries WHERE document_id = p_document;
  DELETE FROM public.pages WHERE document_id = p_document;
  -- With it: extractions, reviews, line items, flags, passages, citations.
  DELETE FROM public.sub_documents WHERE document_id = p_document;
  UPDATE public.jobs SET input = jsonb_build_object('document_id', p_document), output = NULL, error = NULL
   WHERE tenant_id = t AND type <> 'retention'
     AND (document_id = p_document OR input ->> 'document_id' = p_document);
  UPDATE public.jobs SET input = jsonb_build_object('document_id', p_document)
   WHERE tenant_id = t AND type = 'retention' AND input ->> 'document_id' = p_document;
  UPDATE public.documents
     SET status = 'deleted', original_filename = '', sha256 = repeat('0', 64), raw_key = '',
         normalized_pdf_key = NULL, ir_key = NULL, status_reason = NULL, language = NULL,
         index_status = NULL, updated_at = now()
   WHERE id = p_document;
  INSERT INTO public.audit_log (tenant_id, actor_type, actor_id, action, target_type, target_id)
  VALUES (t, 'system', 'retention', 'document.purged', 'document', p_document);
END
$$;

-- ---------------------------------------------------------------- the retention period
-- Any tenant. A document that still waits for a person gets 7 more days (EDGE_CASES #42).
CREATE FUNCTION expire_documents(p_limit int) RETURNS int
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
  r record;
  n int := 0;
BEGIN
  FOR r IN
    SELECT d.id FROM public.documents d JOIN public.tenant_settings s ON s.tenant_id = d.tenant_id
     WHERE d.deleted_at IS NULL
       AND d.created_at < now() - make_interval(
             days => s.retention_days + CASE WHEN d.status = 'needs_review' THEN 7 ELSE 0 END)
     ORDER BY d.created_at LIMIT p_limit FOR UPDATE OF d SKIP LOCKED
  LOOP
    IF public.delete_document(r.id, 'retention period', 'system', 'retention', NULL) THEN
      n := n + 1;
    END IF;
  END LOOP;
  -- A question can hold personal data too. Its citations go with it.
  DELETE FROM public.questions q USING public.tenant_settings s
   WHERE s.tenant_id = q.tenant_id AND q.created_at < now() - make_interval(days => s.retention_days);
  RETURN n;
END
$$;
CREATE INDEX documents_live_created_idx ON documents (created_at) WHERE deleted_at IS NULL;

ALTER TABLE tenant_settings ADD CONSTRAINT retention_days_max CHECK (retention_days <= 3650);

REVOKE ALL ON FUNCTION delete_document(text, text, text, text, inet), purge_document(text), expire_documents(int)
  FROM PUBLIC;
GRANT EXECUTE ON FUNCTION delete_document(text, text, text, text, inet), purge_document(text), expire_documents(int)
  TO pp_app;
