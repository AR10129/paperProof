-- name: ListReviewQueue :many
-- Oldest first: nothing waits forever.
SELECT s.id, s.document_id, s.doc_type, s.page_start, s.page_end, s.sign_off_reasons,
       (s.sign_off_reasons <> '{}' AND s.signed_off_at IS NULL)::boolean AS needs_sign_off,
       d.original_filename, s.created_at,
       (SELECT count(*) FROM extractions e
         WHERE e.sub_document_id = s.id AND e.route = 'needs_review' AND e.final_source IS NULL) AS open_fields
FROM sub_documents s JOIN documents d ON d.id = s.document_id
WHERE s.tenant_id = $1 AND s.status = 'needs_review' AND d.status = 'needs_review' AND d.deleted_at IS NULL
ORDER BY s.created_at, s.id
LIMIT $2;

-- name: CountReviewQueue :one
SELECT count(*) FROM sub_documents s JOIN documents d ON d.id = s.document_id
WHERE s.tenant_id = $1 AND s.status = 'needs_review' AND d.status = 'needs_review' AND d.deleted_at IS NULL;

-- name: LockDocumentOfExtraction :one
-- Reviews of one document happen one after another: the last one finishes it.
SELECT d.* FROM documents d
WHERE d.tenant_id = $1 AND d.deleted_at IS NULL AND d.id = (
  SELECT s.document_id FROM sub_documents s JOIN extractions e ON e.sub_document_id = s.id WHERE e.id = $2)
FOR UPDATE;

-- name: LockDocumentOfSubDocument :one
SELECT d.* FROM documents d
WHERE d.tenant_id = $1 AND d.deleted_at IS NULL
  AND d.id = (SELECT s.document_id FROM sub_documents s WHERE s.id = $2)
FOR UPDATE;

-- name: GetExtraction :one
SELECT * FROM extractions WHERE tenant_id = $1 AND id = $2;

-- name: SettleExtraction :one
UPDATE extractions SET final_value = $3, final_source = $4, version = version + 1
WHERE tenant_id = $1 AND id = $2 AND version = $5
RETURNING *;

-- name: InsertReview :exec
INSERT INTO reviews (id, tenant_id, extraction_id, reviewer_type, reviewer_id, action, before, after, extraction_version)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9);

-- name: GetSubDocument :one
SELECT * FROM sub_documents WHERE tenant_id = $1 AND id = $2;

-- name: SignOffSubDocument :execrows
UPDATE sub_documents SET signed_off_by = $3, signed_off_at = now(), version = version + 1, updated_at = now()
WHERE tenant_id = $1 AND id = $2 AND version = $4 AND signed_off_at IS NULL;

-- name: FinishDocument :one
SELECT finish_document(sqlc.arg(document_id)::text)::boolean AS finished;

-- name: GetPageImageKey :one
SELECT image_key FROM pages WHERE tenant_id = $1 AND document_id = $2 AND page_no = $3;

-- name: UpdateTenantSettings :one
UPDATE tenant_settings SET review_threshold = sqlc.narg(review_threshold), max_cost_usd_per_doc = sqlc.arg(max_cost_usd_per_doc),
       retention_days = coalesce(sqlc.narg(retention_days), retention_days),
       redaction_enabled = coalesce(sqlc.narg(redaction_enabled), redaction_enabled),
       llm_backend = coalesce(sqlc.narg(llm_backend), llm_backend), version = version + 1
WHERE tenant_id = sqlc.arg(tenant_id) AND version = sqlc.arg(version)
RETURNING *;
