-- name: AuthAPIKey :one
SELECT a.id::text AS id, a.tenant_id::text AS tenant_id, a.key_hash::bytea AS key_hash, a.scopes::text[] AS scopes,
       a.rate_limit_per_min::int AS rate_limit_per_min, a.revoked_at::timestamptz AS revoked_at
FROM auth_api_key(sqlc.arg(prefix)::text) a;

-- name: AuthUsersByEmail :many
SELECT a.id::text AS id, a.tenant_id::text AS tenant_id, a.password_hash::text AS password_hash
FROM auth_users_by_email(sqlc.arg(email)::text) a;

-- name: AuthSession :one
SELECT a.user_id::text AS user_id, a.tenant_id::text AS tenant_id, a.role::text AS role, a.email::text AS email
FROM auth_session(sqlc.arg(token_hash)::bytea) a;

-- name: CreateSession :exec
INSERT INTO sessions (token_hash, tenant_id, user_id, expires_at) VALUES ($1, $2, $3, $4);

-- name: DeleteSession :exec
DELETE FROM sessions WHERE token_hash = $1 OR expires_at < now();

-- name: CreateUser :exec
INSERT INTO users (id, tenant_id, email, password_hash, role) VALUES ($1, $2, $3, $4, $5);

-- name: CreateTenant :exec
INSERT INTO tenants (id, name) VALUES ($1, $2);

-- name: CreateTenantSettings :exec
INSERT INTO tenant_settings (tenant_id) VALUES ($1);

-- name: CreateAPIKey :exec
INSERT INTO api_keys (id, tenant_id, prefix, key_hash, name, scopes)
VALUES ($1, $2, $3, $4, $5, $6);
