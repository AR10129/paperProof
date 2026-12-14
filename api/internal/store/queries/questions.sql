-- name: CountPendingQuestions :one
SELECT count(*) FROM questions
WHERE tenant_id = $1 AND status = 'pending' AND created_at > now() - interval '10 minutes';

-- name: SearchableDocuments :many
SELECT id, index_status FROM documents
WHERE tenant_id = $1 AND id = ANY (sqlc.arg(ids)::text[]) AND deleted_at IS NULL;

-- name: InsertQuestion :exec
INSERT INTO questions (id, tenant_id, actor_type, actor_id, question, scope)
VALUES ($1, $2, $3, $4, $5, $6);

-- name: GetQuestion :one
SELECT * FROM questions WHERE tenant_id = $1 AND id = $2;

-- name: ListCitations :many
SELECT c.document_id, c.sub_document_id, c.quote, c.highlight, c.part, c.section_path, c.places, c.score,
       d.original_filename, s.doc_type
FROM citations c JOIN documents d ON d.id = c.document_id JOIN sub_documents s ON s.id = c.sub_document_id
WHERE c.tenant_id = $1 AND c.question_id = $2 AND d.deleted_at IS NULL
ORDER BY c.citation_no;

-- name: CountUnsearchable :one
-- Documents that are not in the index: still being read, or failed.
SELECT count(*) FROM documents
WHERE tenant_id = $1 AND deleted_at IS NULL AND index_status IS DISTINCT FROM 'ready';

-- name: ListReindexable :many
-- Classified documents and the file their text is in. Documents still being read are indexed anyway.
SELECT d.id, j.input->>'ir_key' AS ir_key, j.input->>'ir_sha256' AS ir_sha256
FROM documents d
JOIN LATERAL (SELECT input FROM jobs WHERE document_id = d.id AND type = 'classify' AND status = 'succeeded'
              ORDER BY finished_at DESC LIMIT 1) j ON true
WHERE d.tenant_id = $1 AND d.deleted_at IS NULL
  AND (sqlc.arg(everything)::boolean OR d.index_status IS NULL OR d.index_status = 'failed')
ORDER BY d.id;

-- name: SetIndexPending :exec
UPDATE documents SET index_status = 'pending' WHERE tenant_id = $1 AND id = $2;
