-- name: AuthAPIKey :one
SELECT a.id::text AS id, a.tenant_id::text AS tenant_id, a.key_hash::bytea AS key_hash,
       a.rate_limit_per_min::int AS rate_limit_per_min, a.revoked_at::timestamptz AS revoked_at
FROM auth_api_key(sqlc.arg(prefix)::text) a;

-- name: CreateTenant :exec
INSERT INTO tenants (id, name) VALUES ($1, $2);

-- name: CreateTenantSettings :exec
INSERT INTO tenant_settings (tenant_id) VALUES ($1);

-- name: CreateAPIKey :exec
INSERT INTO api_keys (id, tenant_id, prefix, key_hash, name, scopes)
VALUES ($1, $2, $3, $4, $5, $6);
