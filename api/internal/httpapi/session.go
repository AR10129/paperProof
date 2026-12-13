package httpapi

import (
	"encoding/json"
	"net/http"
	"strings"
	"time"

	"github.com/jackc/pgx/v5/pgtype"

	"paperproof/api/internal/auth"
	"paperproof/api/internal/store"
)

const (
	sessionCookie   = "pp_session"
	sessionTTL      = 12 * time.Hour // a working day; no sliding renewal
	loginsPerMin    = 10             // per address and per e-mail
	maxPasswordSize = 256
)

type meDTO struct {
	ActorType string   `json:"actor_type"`
	ID        string   `json:"id"`
	Email     string   `json:"email,omitempty"`
	Role      string   `json:"role,omitempty"`
	Scopes    []string `json:"scopes"`
}

func toMe(p Principal) meDTO {
	return meDTO{ActorType: p.ActorType, ID: p.ActorID, Email: p.Email, Role: p.Role, Scopes: p.Scopes}
}

// readJSON decodes a small request body strictly; on failure it has answered already.
func readJSON(w http.ResponseWriter, r *http.Request, into any) bool {
	dec := json.NewDecoder(http.MaxBytesReader(w, r.Body, 64<<10))
	dec.DisallowUnknownFields()
	if err := dec.Decode(into); err != nil {
		writeError(w, r, http.StatusBadRequest, "bad_request", "the body is not the expected JSON: "+err.Error())
		return false
	}
	return true
}

func (s *Server) handleLogin(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	if s.sameOrigin.Check(r) != nil {
		writeError(w, r, http.StatusForbidden, "cross_origin", "this request comes from another site")
		return
	}
	var in struct {
		Email    string `json:"email"`
		Password string `json:"password"`
	}
	if !readJSON(w, r, &in) {
		return
	}
	in.Email = strings.ToLower(strings.TrimSpace(in.Email))
	if in.Email == "" || len(in.Email) > 254 || in.Password == "" || len(in.Password) > maxPasswordSize {
		writeError(w, r, http.StatusUnauthorized, "bad_login", "wrong e-mail or password")
		return
	}
	from := "unknown"
	if ip := s.clientIP(r); ip != nil {
		from = ip.String()
	}
	for _, k := range []string{"login-ip:" + from, "login-email:" + in.Email} {
		if ok, retry := s.limiter.allow(k, loginsPerMin); !ok {
			tooMany(w, r, retry, "too many attempts; wait a moment")
			return
		}
	}
	// argon2 takes 64 MB each time: a burst of logins must wait, not exhaust the memory.
	select {
	case s.loginSlots <- struct{}{}:
		defer func() { <-s.loginSlots }()
	case <-ctx.Done():
		return
	}

	users, err := s.db.Global().AuthUsersByEmail(ctx, in.Email)
	if err != nil {
		s.internalError(w, r, "login lookup", err)
		return
	}
	var user *store.AuthUsersByEmailRow
	for i := range users {
		ok, err := auth.VerifyPassword(in.Password, users[i].PasswordHash)
		if err != nil {
			s.log.Error("stored password hash", "user_id", users[i].ID, "err", err)
		}
		if ok {
			user = &users[i]
			break
		}
	}
	if user == nil {
		if len(users) == 0 { // same time as for a known address, so the answer does not tell which exist
			_, _ = auth.VerifyPassword(in.Password, s.dummyHash())
		}
		writeError(w, r, http.StatusUnauthorized, "bad_login", "wrong e-mail or password")
		return
	}

	token := auth.RandomToken(32)
	expires := pgtype.Timestamptz{Time: time.Now().Add(sessionTTL), Valid: true}
	err = s.db.InTenant(ctx, user.TenantID, func(q *store.Queries) error {
		if err := q.CreateSession(ctx, store.CreateSessionParams{TokenHash: auth.HashToken(token),
			TenantID: user.TenantID, UserID: user.ID, ExpiresAt: expires}); err != nil {
			return err
		}
		return q.InsertAudit(ctx, store.InsertAuditParams{TenantID: user.TenantID, ActorType: actorUser, ActorID: user.ID,
			Action: "session.create", TargetType: "user", TargetID: user.ID, Ip: s.clientIP(r)})
	})
	if err != nil {
		s.internalError(w, r, "create session", err)
		return
	}
	p, err := s.auth.Session(ctx, token)
	if err != nil {
		s.internalError(w, r, "read session", err)
		return
	}
	http.SetCookie(w, s.cookie(token, int(sessionTTL.Seconds())))
	writeJSON(w, http.StatusOK, toMe(p))
}

func (s *Server) cookie(value string, maxAge int) *http.Cookie {
	return &http.Cookie{Name: sessionCookie, Value: value, Path: "/", MaxAge: maxAge, HttpOnly: true,
		Secure: !s.insecureCookies, SameSite: http.SameSiteStrictMode}
}

func (s *Server) handleMe(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, http.StatusOK, toMe(principal(r.Context())))
}

func (s *Server) handleLogout(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	p := principal(ctx)
	if c, err := r.Cookie(sessionCookie); err == nil && p.ActorType == actorUser {
		if err := s.db.InTenant(ctx, p.TenantID, func(q *store.Queries) error {
			return q.DeleteSession(ctx, auth.HashToken(c.Value))
		}); err != nil {
			s.internalError(w, r, "delete session", err)
			return
		}
	}
	http.SetCookie(w, s.cookie("", -1))
	w.WriteHeader(http.StatusNoContent)
}
