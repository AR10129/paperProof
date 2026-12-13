-- name: InsertWebhookEndpoint :one
INSERT INTO webhook_endpoints (id, tenant_id, url, secret_enc) VALUES ($1, $2, $3, $4) RETURNING *;

-- name: ListWebhookEndpoints :many
SELECT * FROM webhook_endpoints WHERE tenant_id = $1 ORDER BY created_at, id;

-- name: CountWebhookEndpoints :one
SELECT count(*) FROM webhook_endpoints WHERE tenant_id = $1;

-- name: DeleteWebhookEndpoint :execrows
DELETE FROM webhook_endpoints WHERE tenant_id = $1 AND id = $2;

-- name: ListWebhookDeliveries :many
SELECT id, document_id, event, status, attempts, next_attempt_at, last_status, last_error, created_at, delivered_at
FROM webhook_deliveries WHERE tenant_id = $1 AND endpoint_id = $2
ORDER BY created_at DESC, id LIMIT $3;

-- name: ClaimWebhookDeliveries :many
SELECT c.id::text AS id, c.tenant_id::text AS tenant_id, c.endpoint_id::text AS endpoint_id,
       c.payload::jsonb AS payload, c.attempts::int AS attempts,
       c.created_at::timestamptz AS created_at, c.url::text AS url, c.secret_enc::bytea AS secret_enc
FROM claim_webhook_deliveries(sqlc.arg(max_rows)::int, sqlc.arg(lease_seconds)::int) c;

-- name: FinishWebhookDelivery :exec
-- attempts: a sender whose lease ran out must not overwrite what the next one recorded.
UPDATE webhook_deliveries
SET status = $3, last_status = $4, last_error = $5, next_attempt_at = $6,
    delivered_at = CASE WHEN $3 = 'delivered' THEN now() END
WHERE tenant_id = $1 AND id = $2 AND status = 'pending' AND attempts = $7;
