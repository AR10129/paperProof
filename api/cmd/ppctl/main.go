// Command ppctl is the operator CLI: tenant and API-key administration.
// It connects with PP_ADMIN_DATABASE_URL (migration/owner role).
//
//	ppctl create-tenant -name "Acme"         → prints tenant id and a new API key
//	ppctl create-api-key -tenant ten_... -name ci [-scopes documents:read,review:write]
//	ppctl create-user -tenant ten_... -email a@example.com [-role reviewer]   → prints the password
//	ppctl reindex -tenant ten_... [-all]      → makes documents searchable (again), e.g. after a model change
package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"slices"
	"strings"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"paperproof/api/internal/auth"
	"paperproof/api/internal/ids"
	"paperproof/api/internal/queue"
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
			key, err = createKey(ctx, q, tenantID, *keyName, defaultScopes)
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
		scopes := fs.String("scopes", defaultScopes, "comma-separated: documents:read, documents:write, review:write, admin")
		_ = fs.Parse(os.Args[2:])
		if !ids.HasPrefix(*tenantID, ids.Tenant) {
			fatal("-tenant must be a tenant id (ten_...)")
		}
		var key string
		if err := db.InTenant(ctx, *tenantID, func(q *store.Queries) (err error) {
			key, err = createKey(ctx, q, *tenantID, *keyName, *scopes)
			return err
		}); err != nil {
			fatal(err.Error())
		}
		fmt.Printf("api_key=%s\n", key)
	case "create-user":
		fs := flag.NewFlagSet("create-user", flag.ExitOnError)
		tenantID := fs.String("tenant", "", "tenant id")
		email := fs.String("email", "", "e-mail address to sign in with")
		role := fs.String("role", "reviewer", "viewer, reviewer or admin")
		_ = fs.Parse(os.Args[2:])
		if !ids.HasPrefix(*tenantID, ids.Tenant) || !strings.Contains(*email, "@") {
			fatal("-tenant (ten_...) and -email are required")
		}
		// Generated, never typed: it would stay in the shell history.
		password := auth.RandomToken(15)
		hash, err := auth.HashPassword(password)
		if err != nil {
			fatal(err.Error())
		}
		id := ids.New(ids.User)
		if err := db.InTenant(ctx, *tenantID, func(q *store.Queries) error {
			return q.CreateUser(ctx, store.CreateUserParams{ID: id, TenantID: *tenantID,
				Email: strings.ToLower(strings.TrimSpace(*email)), PasswordHash: hash, Role: *role})
		}); err != nil {
			fatal(err.Error())
		}
		fmt.Printf("user_id=%s\npassword=%s\n", id, password)
		fmt.Fprintln(os.Stderr, "Store the password now; it cannot be shown again.")
	case "reindex":
		fs := flag.NewFlagSet("reindex", flag.ExitOnError)
		tenantID := fs.String("tenant", "", "tenant id")
		all := fs.Bool("all", false, "also documents that are searchable already")
		_ = fs.Parse(os.Args[2:])
		if !ids.HasPrefix(*tenantID, ids.Tenant) {
			fatal("-tenant must be a tenant id (ten_...)")
		}
		n, err := reindex(ctx, db, *tenantID, *all)
		if err != nil {
			fatal(err.Error())
		}
		fmt.Printf("queued=%d\n", n)
	default:
		usage()
	}
}

func reindex(ctx context.Context, db *store.DB, tenantID string, all bool) (n int, err error) {
	err = db.InTenant(ctx, tenantID, func(q *store.Queries) error {
		docs, err := q.ListReindexable(ctx, store.ListReindexableParams{TenantID: tenantID, Everything: all})
		if err != nil {
			return err
		}
		n = len(docs)
		for _, d := range docs {
			input, err := json.Marshal(map[string]any{"document_id": d.ID, "ir_key": d.IrKey, "ir_sha256": d.IrSha256})
			if err != nil {
				return err
			}
			id := ids.New(ids.Job) // in the key too: this time the same work is wanted again
			if _, err := q.InsertJob(ctx, store.InsertJobParams{ID: id, TenantID: tenantID, Type: queue.TypeIndex,
				IdempotencyKey: queue.IdempotencyKey(queue.TypeIndex, id), Input: input, Versions: []byte("{}")}); err != nil {
				return err
			}
			if err := q.SetIndexPending(ctx, store.SetIndexPendingParams{TenantID: tenantID, ID: d.ID}); err != nil {
				return err
			}
		}
		return nil
	})
	return n, err
}

const defaultScopes = "documents:write,documents:read"

var knownScopes = []string{"documents:read", "documents:write", "review:write", "admin"}

func createKey(ctx context.Context, q *store.Queries, tenantID, name, scopes string) (string, error) {
	list := strings.Split(scopes, ",")
	for _, s := range list {
		if !slices.Contains(knownScopes, s) {
			return "", fmt.Errorf("unknown scope %q (known: %s)", s, strings.Join(knownScopes, ", "))
		}
	}
	full, prefix, hash, err := auth.GenerateAPIKey()
	if err != nil {
		return "", err
	}
	return full, q.CreateAPIKey(ctx, store.CreateAPIKeyParams{
		ID: ids.New(ids.APIKey), TenantID: tenantID, Prefix: prefix, KeyHash: hash, Name: name,
		Scopes: list,
	})
}

func usage() {
	fmt.Fprintln(os.Stderr, "usage: ppctl create-tenant -name NAME | create-api-key -tenant ID [-name NAME] [-scopes LIST] | create-user -tenant ID -email E [-role ROLE] | reindex -tenant ID [-all]")
	os.Exit(2)
}

func fatal(msg string) {
	fmt.Fprintln(os.Stderr, "error:", msg)
	os.Exit(1)
}
