package store

import (
	"context"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

// DB wraps the pool. Every tenant-scoped access goes through InTenant so that
// Postgres RLS (app.tenant_id) is always set for the transaction.
type DB struct {
	Pool *pgxpool.Pool
}

// InTenant runs fn in a transaction with app.tenant_id set (transaction-local,
// so it can never leak to another request through the pool).
func (d *DB) InTenant(ctx context.Context, tenantID string, fn func(q *Queries) error) error {
	return pgx.BeginFunc(ctx, d.Pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT set_config('app.tenant_id', $1, true)", tenantID); err != nil {
			return err
		}
		return fn(New(tx))
	})
}

// Global returns queries that run without a tenant (only privileged SECURITY
// DEFINER functions such as auth_api_key are usable this way under RLS).
func (d *DB) Global() *Queries { return New(d.Pool) }
