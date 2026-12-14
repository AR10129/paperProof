-- name: GetTenantSettings :one
SELECT * FROM tenant_settings WHERE tenant_id = $1;

-- name: GetDocumentBySHA :one
SELECT * FROM documents WHERE tenant_id = $1 AND sha256 = $2 AND deleted_at IS NULL;

-- name: InsertDocument :one
-- Returns no rows when a live document with (tenant_id, sha256) exists (concurrent duplicate upload).
INSERT INTO documents (id, tenant_id, sha256, original_filename, mime, size_bytes, raw_key, trace_id, batch_id)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
ON CONFLICT (tenant_id, sha256) WHERE deleted_at IS NULL DO NOTHING
RETURNING *;

-- name: GetDocument :one
SELECT * FROM documents WHERE tenant_id = $1 AND id = $2 AND deleted_at IS NULL;

-- name: ListDocuments :many
SELECT * FROM documents
WHERE tenant_id = $1 AND deleted_at IS NULL
ORDER BY created_at DESC, id DESC
LIMIT $2;

-- name: ListJobsForDocument :many
SELECT id, type, status, attempts, max_attempts, error, created_at, started_at, finished_at, duration_ms
FROM jobs WHERE tenant_id = $1 AND document_id = $2
ORDER BY created_at, id;

-- name: ListPagesForDocument :many
SELECT page_no, width, height, rotation, deskew_angle, page_kind, blank, page_label
FROM pages WHERE tenant_id = $1 AND document_id = $2
ORDER BY page_no;

-- name: InsertJob :one
-- Returns no rows when the idempotency key already exists.
INSERT INTO jobs (id, tenant_id, document_id, type, priority, idempotency_key, input, versions, traceparent)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
ON CONFLICT (idempotency_key) DO NOTHING
RETURNING id;

-- name: DeleteDocument :one
-- False when there is no such document. Files and text go in a `retention` job.
SELECT delete_document(sqlc.arg(id)::text, 'requested', sqlc.arg(actor_type)::text, sqlc.arg(actor_id)::text,
                       sqlc.narg(ip)::inet)::boolean AS deleted;

-- name: InsertAudit :exec
INSERT INTO audit_log (tenant_id, actor_type, actor_id, action, target_type, target_id, before, after, ip)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9);

-- name: ListSubDocuments :many
SELECT id, page_start, page_end, doc_type, doc_type_confidence, doc_type_source, versions, structure,
       status, sign_off_reasons, signed_off_by, signed_off_at, version
FROM sub_documents WHERE tenant_id = $1 AND document_id = $2
ORDER BY page_start, id;

-- name: ListExtractionsForDocument :many
SELECT e.sub_document_id, e.id, e.field, e.value, e.raw_value, e.status, e.confidence, e.problems, e.evidence,
       e.origin, e.route, e.review_reasons, e.final_value, e.final_source, e.version,
       coalesce(r.action, '')::text AS review_action, coalesce(r.reviewer_id, '')::text AS reviewer_id,
       coalesce(u.email::text, k.name, '')::text AS reviewer_name,
       r.created_at AS reviewed_at
FROM extractions e JOIN sub_documents s ON s.id = e.sub_document_id
LEFT JOIN LATERAL (SELECT action, reviewer_id, created_at FROM reviews
                   WHERE extraction_id = e.id ORDER BY created_at DESC, id DESC LIMIT 1) r ON true
LEFT JOIN users u ON u.id = r.reviewer_id
LEFT JOIN api_keys k ON k.id = r.reviewer_id
WHERE e.tenant_id = $1 AND s.document_id = $2
ORDER BY e.sub_document_id, e.field;

-- name: ListLineItemsForDocument :many
SELECT l.sub_document_id, l.row_no, l.fields
FROM line_items l JOIN sub_documents s ON s.id = l.sub_document_id
WHERE l.tenant_id = $1 AND s.document_id = $2
ORDER BY l.sub_document_id, l.row_no;

-- name: ListFlagsForDocument :many
SELECT f.sub_document_id, f.code, f.severity, f.message, f.fields, f.evidence
FROM flags f JOIN sub_documents s ON s.id = f.sub_document_id
WHERE f.tenant_id = $1 AND s.document_id = $2
ORDER BY f.sub_document_id, f.code, f.id;
