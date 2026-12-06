package httpapi

import (
	"context"
	"errors"
	"math"
	"net/http"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"
	"golang.org/x/time/rate"

	"paperproof/api/internal/auth"
	"paperproof/api/internal/store"
)

// Principal is the authenticated caller.
type Principal struct {
	TenantID        string
	KeyID           string
	RateLimitPerMin int
}

func principal(ctx context.Context) Principal {
	p, _ := ctx.Value(ctxPrincipal).(Principal)
	return p
}

var errUnauthenticated = errors.New("unauthenticated")

type authenticator interface {
	Authenticate(ctx context.Context, apiKey string) (Principal, error)
}

type dbAuthenticator struct{ db *store.DB }

func (a *dbAuthenticator) Authenticate(ctx context.Context, key string) (Principal, error) {
	prefix, err := auth.ParseAPIKey(key)
	if err != nil {
		return Principal{}, errUnauthenticated
	}
	row, err := a.db.Global().AuthAPIKey(ctx, prefix)
	if errors.Is(err, pgx.ErrNoRows) {
		return Principal{}, errUnauthenticated
	}
	if err != nil {
		return Principal{}, err
	}
	if row.RevokedAt.Valid || !auth.VerifyAPIKey(key, row.KeyHash) {
		return Principal{}, errUnauthenticated
	}
	return Principal{TenantID: row.TenantID, KeyID: row.ID, RateLimitPerMin: int(row.RateLimitPerMin)}, nil
}

func (s *Server) requireAPIKey(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		key, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
		if !ok || key == "" {
			writeError(w, r, http.StatusUnauthorized, "unauthenticated", "missing bearer api key")
			return
		}
		p, err := s.auth.Authenticate(r.Context(), strings.TrimSpace(key))
		if errors.Is(err, errUnauthenticated) {
			writeError(w, r, http.StatusUnauthorized, "unauthenticated", "invalid api key")
			return
		}
		if err != nil {
			s.log.Error("auth lookup", "err", err, "request_id", requestID(r.Context()))
			writeError(w, r, http.StatusInternalServerError, "internal", "internal server error")
			return
		}
		if ok, retry := s.limiter.allow(p.KeyID, p.RateLimitPerMin); !ok {
			w.Header().Set("Retry-After", strconv.Itoa(int(math.Ceil(retry.Seconds()))))
			writeError(w, r, http.StatusTooManyRequests, "rate_limited", "rate limit exceeded for this api key")
			return
		}
		next.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), ctxPrincipal, p)))
	})
}

// keyLimiter is a per-API-key token bucket. In-memory, so per replica (ADR-0004).
type keyLimiter struct {
	mu sync.Mutex
	m  map[string]*rate.Limiter
}

func newKeyLimiter() *keyLimiter { return &keyLimiter{m: map[string]*rate.Limiter{}} }

func (k *keyLimiter) allow(keyID string, perMin int) (bool, time.Duration) {
	if perMin <= 0 {
		perMin = 60
	}
	k.mu.Lock()
	l, ok := k.m[keyID]
	if !ok || l.Limit() != rate.Limit(float64(perMin)/60) {
		l = rate.NewLimiter(rate.Limit(float64(perMin)/60), max(5, perMin/4))
		k.m[keyID] = l
	}
	k.mu.Unlock()
	res := l.Reserve()
	if d := res.Delay(); d > 0 {
		res.Cancel()
		return false, d
	}
	return true, 0
}
