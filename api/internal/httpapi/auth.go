package httpapi

import (
	"context"
	"errors"
	"math"
	"net/http"
	"slices"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"
	"golang.org/x/time/rate"

	"paperproof/api/internal/auth"
	"paperproof/api/internal/store"
)

// Scopes of an API key. A user's role stands for a set of them.
const (
	scopeRead   = "documents:read"
	scopeWrite  = "documents:write"
	scopeReview = "review:write"
	scopeAdmin  = "admin"
)

var roleScopes = map[string][]string{
	"viewer":   {scopeRead},
	"reviewer": {scopeRead, scopeWrite, scopeReview},
	"admin":    {scopeRead, scopeWrite, scopeReview, scopeAdmin},
}

const (
	actorUser   = "user"
	actorAPIKey = "api_key"

	userRatePerMin = 600 // a person reviewing: page images and one request per decision
)

// Principal is the authenticated caller: a program with an API key, or a person with a session.
type Principal struct {
	TenantID        string
	ActorType       string
	ActorID         string
	Email           string // people only
	Role            string // people only
	Scopes          []string
	RateLimitPerMin int
}

func principal(ctx context.Context) Principal {
	p, _ := ctx.Value(ctxPrincipal).(Principal)
	return p
}

var errUnauthenticated = errors.New("unauthenticated")

type authenticator interface {
	Authenticate(ctx context.Context, apiKey string) (Principal, error)
	Session(ctx context.Context, token string) (Principal, error)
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
	return Principal{TenantID: row.TenantID, ActorType: actorAPIKey, ActorID: row.ID, Scopes: row.Scopes,
		RateLimitPerMin: int(row.RateLimitPerMin)}, nil
}

func (a *dbAuthenticator) Session(ctx context.Context, token string) (Principal, error) {
	row, err := a.db.Global().AuthSession(ctx, auth.HashToken(token))
	if errors.Is(err, pgx.ErrNoRows) {
		return Principal{}, errUnauthenticated
	}
	if err != nil {
		return Principal{}, err
	}
	return Principal{TenantID: row.TenantID, ActorType: actorUser, ActorID: row.UserID, Email: row.Email,
		Role: row.Role, Scopes: roleScopes[row.Role], RateLimitPerMin: userRatePerMin}, nil
}

// identify finds the caller. A request with an Authorization header is judged by that alone.
func (s *Server) identify(r *http.Request) (Principal, error) {
	if h := r.Header.Get("Authorization"); h != "" {
		key, ok := strings.CutPrefix(h, "Bearer ")
		if key = strings.TrimSpace(key); !ok || key == "" {
			return Principal{}, errUnauthenticated
		}
		return s.auth.Authenticate(r.Context(), key)
	}
	c, err := r.Cookie(sessionCookie)
	if err != nil || c.Value == "" {
		return Principal{}, errUnauthenticated
	}
	return s.auth.Session(r.Context(), c.Value)
}

// require lets a caller through who is authenticated and has the scope ("" = any caller).
func (s *Server) require(scope string, next http.HandlerFunc) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		p, err := s.identify(r)
		if errors.Is(err, errUnauthenticated) {
			writeError(w, r, http.StatusUnauthorized, "unauthenticated", "sign in, or send a valid api key")
			return
		}
		if err != nil {
			s.log.Error("auth lookup", "err", err, "request_id", requestID(r.Context()))
			writeError(w, r, http.StatusInternalServerError, "internal", "internal server error")
			return
		}
		// The browser sends the cookie by itself, so another site could act for the user. Keys are
		// never sent by themselves.
		if p.ActorType == actorUser && s.sameOrigin.Check(r) != nil {
			writeError(w, r, http.StatusForbidden, "cross_origin", "this request comes from another site")
			return
		}
		if ok, retry := s.limiter.allow(p.ActorID, p.RateLimitPerMin); !ok {
			tooMany(w, r, retry, "rate limit exceeded")
			return
		}
		if scope != "" && !slices.Contains(p.Scopes, scope) {
			writeError(w, r, http.StatusForbidden, "forbidden", "this needs the scope "+scope)
			return
		}
		next(w, r.WithContext(context.WithValue(r.Context(), ctxPrincipal, p)))
	})
}

func tooMany(w http.ResponseWriter, r *http.Request, retry time.Duration, msg string) {
	w.Header().Set("Retry-After", strconv.Itoa(int(math.Ceil(retry.Seconds()))))
	writeError(w, r, http.StatusTooManyRequests, "rate_limited", msg)
}

// keyLimiter is a token bucket per caller. In-memory, so per replica (ADR-0004).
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
