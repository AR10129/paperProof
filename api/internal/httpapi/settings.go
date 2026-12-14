package httpapi

import (
	"encoding/json"
	"errors"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgtype"

	"paperproof/api/internal/auth"
	"paperproof/api/internal/ids"
	"paperproof/api/internal/store"
	"paperproof/api/internal/webhook"
)

const maxWebhooks = 10 // per tenant

// ---------------------------------------------------------------- settings

type settingsDTO struct {
	// Null: the threshold that was chosen on labelled data for each document type.
	ReviewThreshold  *float64 `json:"review_threshold"`
	MaxCostUSDPerDoc float64  `json:"max_cost_usd_per_doc"`
	MaxFileMB        int32    `json:"max_file_mb"`
	MaxPages         int32    `json:"max_pages"`
	RetentionDays    int32    `json:"retention_days"`
	RedactionEnabled bool     `json:"redaction_enabled"` // hide personal data from language models
	LLMBackend       string   `json:"llm_backend"`       // hosted | selfhost
	Version          int32    `json:"version"`
}

func numericPtr(n pgtype.Numeric) *float64 {
	f, err := n.Float64Value()
	if err != nil || !f.Valid {
		return nil
	}
	return &f.Float64
}

// optional is SQL NULL for a value that was not sent.
func optional[T, N any](v *T, some func(T) N) (n N) {
	if v != nil {
		n = some(*v)
	}
	return n
}

func toNumeric(f *float64) (n pgtype.Numeric, err error) {
	if f == nil {
		return n, nil
	}
	err = n.Scan(strconv.FormatFloat(*f, 'f', -1, 64))
	return n, err
}

func toSettings(t store.TenantSetting) settingsDTO {
	d := settingsDTO{ReviewThreshold: numericPtr(t.ReviewThreshold), MaxFileMB: t.MaxFileMb, MaxPages: t.MaxPages,
		RetentionDays: t.RetentionDays, RedactionEnabled: t.RedactionEnabled, LLMBackend: t.LlmBackend, Version: t.Version}
	if c := numericPtr(t.MaxCostUsdPerDoc); c != nil {
		d.MaxCostUSDPerDoc = *c
	}
	return d
}

func (s *Server) handleGetSettings(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	p := principal(ctx)
	var t store.TenantSetting
	if err := s.db.InTenant(ctx, p.TenantID, func(q *store.Queries) (err error) {
		t, err = q.GetTenantSettings(ctx, p.TenantID)
		return err
	}); err != nil {
		s.internalError(w, r, "settings", err)
		return
	}
	writeJSON(w, http.StatusOK, toSettings(t))
}

// handlePutSettings changes what a tenant may decide: how sure is sure enough, and the cost limit.
// how long documents are kept, and where their text may go. It applies to documents read from now on,
// except for the retention period, which applies to all.
func (s *Server) handlePutSettings(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	p := principal(ctx)
	var in struct {
		ReviewThreshold  *float64 `json:"review_threshold"`
		MaxCostUSDPerDoc *float64 `json:"max_cost_usd_per_doc"`
		// Missing: not changed.
		RetentionDays    *int32  `json:"retention_days"`
		RedactionEnabled *bool   `json:"redaction_enabled"`
		LLMBackend       *string `json:"llm_backend"`
		Version          int32   `json:"version"`
	}
	if !readJSON(w, r, &in) {
		return
	}
	if d := in.RetentionDays; d != nil && (*d < 1 || *d > 3650) {
		writeError(w, r, http.StatusUnprocessableEntity, "bad_value", "retention_days must be between 1 and 3650")
		return
	}
	if b := in.LLMBackend; b != nil && *b != "hosted" && *b != "selfhost" {
		writeError(w, r, http.StatusUnprocessableEntity, "bad_value", "llm_backend must be hosted or selfhost")
		return
	}
	if t := in.ReviewThreshold; t != nil && (*t < 0 || *t > 1) {
		writeError(w, r, http.StatusUnprocessableEntity, "bad_value", "review_threshold must be between 0 and 1, or null")
		return
	}
	if c := in.MaxCostUSDPerDoc; c == nil || *c < 0 || *c > 1000 {
		writeError(w, r, http.StatusUnprocessableEntity, "bad_value", "max_cost_usd_per_doc must be between 0 and 1000")
		return
	}
	threshold, err1 := toNumeric(in.ReviewThreshold)
	cost, err2 := toNumeric(in.MaxCostUSDPerDoc)
	if err := errors.Join(err1, err2); err != nil {
		s.internalError(w, r, "settings", err)
		return
	}
	var t store.TenantSetting
	err := s.db.InTenant(ctx, p.TenantID, func(q *store.Queries) error {
		old, err := q.GetTenantSettings(ctx, p.TenantID)
		if err != nil {
			return err
		}
		if t, err = q.UpdateTenantSettings(ctx, store.UpdateTenantSettingsParams{TenantID: p.TenantID,
			ReviewThreshold: threshold, MaxCostUsdPerDoc: cost, Version: in.Version,
			RetentionDays:    optional(in.RetentionDays, func(v int32) pgtype.Int4 { return pgtype.Int4{Int32: v, Valid: true} }),
			RedactionEnabled: optional(in.RedactionEnabled, func(v bool) pgtype.Bool { return pgtype.Bool{Bool: v, Valid: true} }),
			LlmBackend:       optional(in.LLMBackend, func(v string) pgtype.Text { return pgtype.Text{String: v, Valid: true} })}); err != nil {
			return err
		}
		before, _ := json.Marshal(toSettings(old))
		after, _ := json.Marshal(toSettings(t))
		return q.InsertAudit(ctx, store.InsertAuditParams{TenantID: p.TenantID, ActorType: p.ActorType, ActorID: p.ActorID,
			Action: "settings.update", TargetType: "tenant", TargetID: p.TenantID, Before: before, After: after, Ip: s.clientIP(r)})
	})
	if errors.Is(err, pgx.ErrNoRows) {
		writeError(w, r, http.StatusConflict, "version_conflict", "the settings were changed in the meantime; load them again")
		return
	}
	if err != nil {
		s.internalError(w, r, "settings", err)
		return
	}
	writeJSON(w, http.StatusOK, toSettings(t))
}

// ---------------------------------------------------------------- webhooks

type webhookDTO struct {
	ID        string    `json:"id"`
	URL       string    `json:"url"`
	Active    bool      `json:"active"`
	CreatedAt time.Time `json:"created_at"`
	Secret    string    `json:"secret,omitempty"` // once, when it is created
}

func toWebhook(e store.WebhookEndpoint) webhookDTO {
	return webhookDTO{ID: e.ID, URL: e.Url, Active: e.Active, CreatedAt: e.CreatedAt.Time}
}

func (s *Server) handleListWebhooks(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	p := principal(ctx)
	var rows []store.WebhookEndpoint
	if err := s.db.InTenant(ctx, p.TenantID, func(q *store.Queries) (err error) {
		rows, err = q.ListWebhookEndpoints(ctx, p.TenantID)
		return err
	}); err != nil {
		s.internalError(w, r, "list webhooks", err)
		return
	}
	out := make([]webhookDTO, 0, len(rows))
	for _, e := range rows {
		out = append(out, toWebhook(e))
	}
	writeJSON(w, http.StatusOK, map[string]any{"webhooks": out})
}

func (s *Server) handleCreateWebhook(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	p := principal(ctx)
	var in struct {
		URL string `json:"url"`
	}
	if !readJSON(w, r, &in) {
		return
	}
	if s.sealer == nil {
		writeError(w, r, http.StatusServiceUnavailable, "not_configured", "webhooks need PP_SECRET_KEY on the server")
		return
	}
	in.URL = strings.TrimSpace(in.URL)
	if err := webhook.CheckURL(in.URL, s.webhookPrivate); err != nil {
		writeError(w, r, http.StatusUnprocessableEntity, "bad_value", err.Error())
		return
	}
	id, secret := ids.New(ids.Webhook), "whsec_"+auth.RandomToken(32)
	var e store.WebhookEndpoint
	tooMany := false
	err := s.db.InTenant(ctx, p.TenantID, func(q *store.Queries) error {
		n, err := q.CountWebhookEndpoints(ctx, p.TenantID)
		if err != nil {
			return err
		}
		if tooMany = n >= maxWebhooks; tooMany {
			return nil
		}
		if e, err = q.InsertWebhookEndpoint(ctx, store.InsertWebhookEndpointParams{ID: id, TenantID: p.TenantID,
			Url: in.URL, SecretEnc: s.sealer.Seal(secret, id)}); err != nil {
			return err
		}
		after, _ := json.Marshal(map[string]string{"url": in.URL})
		return q.InsertAudit(ctx, store.InsertAuditParams{TenantID: p.TenantID, ActorType: p.ActorType, ActorID: p.ActorID,
			Action: "webhook.create", TargetType: "webhook", TargetID: id, After: after, Ip: s.clientIP(r)})
	})
	if err != nil {
		s.internalError(w, r, "create webhook", err)
		return
	}
	if tooMany {
		writeError(w, r, http.StatusConflict, "too_many", "at most "+strconv.Itoa(maxWebhooks)+" webhooks")
		return
	}
	dto := toWebhook(e)
	dto.Secret = secret
	writeJSON(w, http.StatusCreated, dto)
}

func (s *Server) handleDeleteWebhook(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	p := principal(ctx)
	id := r.PathValue("id")
	var n int64
	err := s.db.InTenant(ctx, p.TenantID, func(q *store.Queries) (err error) {
		if n, err = q.DeleteWebhookEndpoint(ctx, store.DeleteWebhookEndpointParams{TenantID: p.TenantID, ID: id}); err != nil || n == 0 {
			return err
		}
		return q.InsertAudit(ctx, store.InsertAuditParams{TenantID: p.TenantID, ActorType: p.ActorType, ActorID: p.ActorID,
			Action: "webhook.delete", TargetType: "webhook", TargetID: id, Ip: s.clientIP(r)})
	})
	if err != nil {
		s.internalError(w, r, "delete webhook", err)
		return
	}
	if n == 0 {
		writeError(w, r, http.StatusNotFound, "not_found", "webhook not found")
		return
	}
	w.WriteHeader(http.StatusNoContent)
}

type deliveryDTO struct {
	ID            string     `json:"id"`
	DocumentID    *string    `json:"document_id"`
	Event         string     `json:"event"`
	Status        string     `json:"status"` // pending | delivered | dead
	Attempts      int32      `json:"attempts"`
	NextAttemptAt *time.Time `json:"next_attempt_at"`
	LastStatus    *int32     `json:"last_status"`
	LastError     *string    `json:"last_error"`
	CreatedAt     time.Time  `json:"created_at"`
	DeliveredAt   *time.Time `json:"delivered_at"`
}

func (s *Server) handleListDeliveries(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	p := principal(ctx)
	limit, ok := queryLimit(w, r)
	if !ok {
		return
	}
	var rows []store.ListWebhookDeliveriesRow
	if err := s.db.InTenant(ctx, p.TenantID, func(q *store.Queries) (err error) {
		rows, err = q.ListWebhookDeliveries(ctx, store.ListWebhookDeliveriesParams{TenantID: p.TenantID,
			EndpointID: r.PathValue("id"), Limit: limit})
		return err
	}); err != nil {
		s.internalError(w, r, "list deliveries", err)
		return
	}
	out := make([]deliveryDTO, 0, len(rows))
	for _, x := range rows {
		d := deliveryDTO{ID: x.ID, DocumentID: textPtr(x.DocumentID), Event: x.Event, Status: x.Status, Attempts: x.Attempts,
			LastError: textPtr(x.LastError), CreatedAt: x.CreatedAt.Time, DeliveredAt: tsPtr(x.DeliveredAt)}
		if x.LastStatus.Valid {
			d.LastStatus = &x.LastStatus.Int32
		}
		if x.Status == "pending" {
			d.NextAttemptAt = tsPtr(x.NextAttemptAt)
		}
		out = append(out, d)
	}
	writeJSON(w, http.StatusOK, map[string]any{"deliveries": out})
}
