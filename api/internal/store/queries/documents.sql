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

-- name: InsertAudit :exec
INSERT INTO audit_log (tenant_id, actor_type, actor_id, action, target_type, target_id, after, ip)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8);

-- name: ListSubDocuments :many
SELECT id, page_start, page_end, doc_type, doc_type_confidence, doc_type_source, versions, structure
FROM sub_documents WHERE tenant_id = $1 AND document_id = $2
ORDER BY page_start, id;

-- name: ListExtractionsForDocument :many
SELECT e.sub_document_id, e.field, e.value, e.raw_value, e.status, e.confidence, e.problems, e.evidence, e.origin
FROM extractions e JOIN sub_documents s ON s.id = e.sub_document_id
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
