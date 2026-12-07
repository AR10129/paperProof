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
