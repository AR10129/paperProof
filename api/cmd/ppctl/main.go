// Command ppctl is the operator CLI: tenant and API-key administration.
// It connects with PP_ADMIN_DATABASE_URL (migration/owner role).
//
//	ppctl create-tenant -name "Acme"         → prints tenant id and a new API key
//	ppctl create-api-key -tenant ten_... -name ci
package main

import (
	"context"
	"flag"
	"fmt"
	"os"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"paperproof/api/internal/auth"
	"paperproof/api/internal/ids"
	"paperproof/api/internal/store"
)

func main() {
	if len(os.Args) < 2 {
		usage()
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	dsn := os.Getenv("PP_ADMIN_DATABASE_URL")
	if dsn == "" {
		fatal("PP_ADMIN_DATABASE_URL is required")
	}
	pool, err := pgxpool.New(ctx, dsn)
	if err != nil {
		fatal(err.Error())
	}
	defer pool.Close()
	db := &store.DB{Pool: pool}

	switch os.Args[1] {
	case "create-tenant":
		fs := flag.NewFlagSet("create-tenant", flag.ExitOnError)
		name := fs.String("name", "", "tenant display name")
		keyName := fs.String("key-name", "default", "name for the initial API key")
		_ = fs.Parse(os.Args[2:])
		if *name == "" {
			fatal("-name is required")
		}
		tenantID := ids.New(ids.Tenant)
		var key string
		err = db.InTenant(ctx, tenantID, func(q *store.Queries) error {
			if err := q.CreateTenant(ctx, store.CreateTenantParams{ID: tenantID, Name: *name}); err != nil {
				return err
			}
			if err := q.CreateTenantSettings(ctx, tenantID); err != nil {
				return err
			}
			key, err = createKey(ctx, q, tenantID, *keyName)
			return err
		})
		if err != nil {
			fatal(err.Error())
		}
		fmt.Printf("tenant_id=%s\napi_key=%s\n", tenantID, key)
		fmt.Fprintln(os.Stderr, "Store the API key now; it cannot be shown again.")
	case "create-api-key":
		fs := flag.NewFlagSet("create-api-key", flag.ExitOnError)
		tenantID := fs.String("tenant", "", "tenant id")
		keyName := fs.String("name", "default", "key name")
		_ = fs.Parse(os.Args[2:])
		if !ids.HasPrefix(*tenantID, ids.Tenant) {
			fatal("-tenant must be a tenant id (ten_...)")
		}
		var key string
		if err := db.InTenant(ctx, *tenantID, func(q *store.Queries) (err error) {
			key, err = createKey(ctx, q, *tenantID, *keyName)
			return err
		}); err != nil {
			fatal(err.Error())
		}
		fmt.Printf("api_key=%s\n", key)
	default:
		usage()
	}
}

func createKey(ctx context.Context, q *store.Queries, tenantID, name string) (string, error) {
	full, prefix, hash, err := auth.GenerateAPIKey()
	if err != nil {
		return "", err
	}
	return full, q.CreateAPIKey(ctx, store.CreateAPIKeyParams{
		ID: ids.New(ids.APIKey), TenantID: tenantID, Prefix: prefix, KeyHash: hash, Name: name,
		Scopes: []string{"documents:write", "documents:read"},
	})
}

func usage() {
	fmt.Fprintln(os.Stderr, "usage: ppctl create-tenant -name NAME | create-api-key -tenant ID [-name NAME]")
	os.Exit(2)
}

func fatal(msg string) {
	fmt.Fprintln(os.Stderr, "error:", msg)
	os.Exit(1)
}
