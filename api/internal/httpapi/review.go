package httpapi

import (
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgtype"

	"paperproof/api/internal/ids"
	"paperproof/api/internal/store"
)

const (
	needsReview    = "needs_review" // a document, a part of it, and the route of a field
	sourcePipeline = "pipeline"
	sourceHuman    = "human"

	actionAccept     = "accept"
	actionEdit       = "edit"
	actionNotPresent = "not_present"
)

type queueItemDTO struct {
	ID               string    `json:"id"`
	DocumentID       string    `json:"document_id"`
	OriginalFilename string    `json:"original_filename"`
	DocType          string    `json:"doc_type"`
	PageStart        int32     `json:"page_start"`
	PageEnd          int32     `json:"page_end"`
	OpenFields       int64     `json:"open_fields"`
	NeedsSignOff     bool      `json:"needs_sign_off"`
	SignOffReasons   []string  `json:"sign_off_reasons"`
	CreatedAt        time.Time `json:"created_at"`
}

func queryLimit(w http.ResponseWriter, r *http.Request) (int32, bool) {
	v := r.URL.Query().Get("limit")
	if v == "" {
		return 50, true
	}
	n, err := strconv.Atoi(v)
	if err != nil || n < 1 || n > 200 {
		writeError(w, r, http.StatusBadRequest, "bad_request", "limit must be 1..200")
		return 0, false
	}
	return int32(n), true
}

// handleReviewQueue lists documents with something for a person to decide, oldest first.
func (s *Server) handleReviewQueue(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	p := principal(ctx)
	limit, ok := queryLimit(w, r)
	if !ok {
		return
	}
	var rows []store.ListReviewQueueRow
	var total int64
	if err := s.db.InTenant(ctx, p.TenantID, func(q *store.Queries) (err error) {
		if rows, err = q.ListReviewQueue(ctx, store.ListReviewQueueParams{TenantID: p.TenantID, Limit: limit}); err != nil {
			return err
		}
		total, err = q.CountReviewQueue(ctx, p.TenantID)
		return err
	}); err != nil {
		s.internalError(w, r, "review queue", err)
		return
	}
	out := make([]queueItemDTO, 0, len(rows))
	for _, x := range rows {
		out = append(out, queueItemDTO{ID: x.ID, DocumentID: x.DocumentID, OriginalFilename: x.OriginalFilename,
			DocType: x.DocType, PageStart: x.PageStart, PageEnd: x.PageEnd, OpenFields: x.OpenFields,
			NeedsSignOff: x.NeedsSignOff, SignOffReasons: x.SignOffReasons, CreatedAt: x.CreatedAt.Time})
	}
	writeJSON(w, http.StatusOK, map[string]any{"items": out, "total": total})
}

// Outcomes of a review transaction that are not errors of ours.
var (
	errConflict   = errors.New("changed since it was read")
	errNotOpen    = errors.New("not open for review")
	errNothing    = errors.New("nothing to accept")
	errFieldsOpen = errors.New("fields are still open")
	errNoSignOff  = errors.New("no sign-off needed")
)

type badValueError struct{ error }

func (s *Server) reviewError(w http.ResponseWriter, r *http.Request, what string, err error) {
	var bad badValueError
	switch {
	case errors.As(err, &bad):
		writeError(w, r, http.StatusUnprocessableEntity, "bad_value", bad.Error())
	case errors.Is(err, pgx.ErrNoRows):
		writeError(w, r, http.StatusNotFound, "not_found", "not found")
	case errors.Is(err, errNotOpen):
		writeError(w, r, http.StatusConflict, "not_in_review", "the document is not waiting for review")
	case errors.Is(err, errNothing):
		writeError(w, r, http.StatusUnprocessableEntity, "nothing_to_accept",
			"no readable value was found: enter one, or mark the field as not present")
	case errors.Is(err, errFieldsOpen):
		writeError(w, r, http.StatusConflict, "fields_open", "decide every open field first")
	case errors.Is(err, errNoSignOff):
		writeError(w, r, http.StatusConflict, "no_sign_off_needed", "this document needs no sign-off")
	default:
		s.internalError(w, r, what, err)
	}
}

type decision struct {
	action string
	value  []byte // nil: the document does not have this field
	source string
}

// decideField turns an action into what is stored. A change that changes nothing is an accept, so it
// never counts as a correction.
func decideField(e store.Extraction, action string, value json.RawMessage) (decision, error) {
	switch action {
	case actionAccept:
		if e.Value == nil && e.Status != "not_found" {
			return decision{}, errNothing
		}
		return decision{actionAccept, e.Value, sourcePipeline}, nil
	case actionNotPresent:
		if e.Status == "not_found" {
			return decision{actionAccept, nil, sourcePipeline}, nil
		}
		return decision{actionNotPresent, nil, sourceHuman}, nil
	}
	typed, err := normalizeValue(e.Field, value)
	if err != nil {
		return decision{}, badValueError{err}
	}
	if e.Value != nil && sameJSON(e.Value, typed) {
		return decision{actionAccept, e.Value, sourcePipeline}, nil
	}
	return decision{actionEdit, typed, sourceHuman}, nil
}

// handleReviewField records one decision about one field. The caller names the version it saw; if
// somebody else decided in the meantime the answer is 409 with what is stored now.
func (s *Server) handleReviewField(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	p := principal(ctx)
	id := r.PathValue("id")
	var in struct {
		Action  string          `json:"action"`
		Value   json.RawMessage `json:"value"`
		Version int32           `json:"version"`
	}
	if !readJSON(w, r, &in) {
		return
	}
	if in.Action != actionAccept && in.Action != actionEdit && in.Action != actionNotPresent {
		writeError(w, r, http.StatusBadRequest, "bad_request", "action must be accept, edit or not_present")
		return
	}
	if !ids.HasPrefix(id, ids.Extraction) {
		writeError(w, r, http.StatusNotFound, "not_found", "not found")
		return
	}

	var finished bool
	var docID string
	var before store.Extraction
	var d decision
	err := s.db.InTenant(ctx, p.TenantID, func(q *store.Queries) error {
		doc, err := q.LockDocumentOfExtraction(ctx, store.LockDocumentOfExtractionParams{TenantID: p.TenantID, ID: id})
		if err != nil {
			return err
		}
		docID = doc.ID
		if before, err = q.GetExtraction(ctx, store.GetExtractionParams{TenantID: p.TenantID, ID: id}); err != nil {
			return err
		}
		if before.Version != in.Version {
			return errConflict
		}
		// A finished part of a file is final even while another part is still open: it may already
		// be an eval case.
		sub, err := q.GetSubDocument(ctx, store.GetSubDocumentParams{TenantID: p.TenantID, ID: before.SubDocumentID})
		if err != nil {
			return err
		}
		if doc.Status != needsReview || sub.Status != needsReview {
			return errNotOpen
		}
		if d, err = decideField(before, in.Action, in.Value); err != nil {
			return err
		}
		if _, err := q.SettleExtraction(ctx, store.SettleExtractionParams{TenantID: p.TenantID, ID: id, FinalValue: d.value,
			FinalSource: pgtype.Text{String: d.source, Valid: true}, Version: in.Version}); err != nil {
			return err
		}
		shown := before.Value // what the reviewer saw: an earlier decision, if there was one
		if before.FinalSource.Valid {
			shown = before.FinalValue
		}
		if err := q.InsertReview(ctx, store.InsertReviewParams{ID: ids.New(ids.Review), TenantID: p.TenantID, ExtractionID: id,
			ReviewerType: p.ActorType, ReviewerID: p.ActorID, Action: d.action, Before: shown, After: d.value,
			ExtractionVersion: in.Version}); err != nil {
			return err
		}
		if err := q.InsertAudit(ctx, store.InsertAuditParams{TenantID: p.TenantID, ActorType: p.ActorType, ActorID: p.ActorID,
			Action: "review." + d.action, TargetType: "extraction", TargetID: id, Before: auditValue(before.Field, shown),
			After: auditValue(before.Field, d.value), Ip: s.clientIP(r)}); err != nil {
			return err
		}
		finished, err = q.FinishDocument(ctx, doc.ID)
		return err
	})
	conflict := errors.Is(err, errConflict)
	if err != nil && !conflict {
		s.reviewError(w, r, "review", err)
		return
	}
	field, err := s.loadField(r, docID, before.SubDocumentID, before.Field)
	if err != nil {
		s.internalError(w, r, "read field", err)
		return
	}
	if conflict {
		s.metrics.reviews.WithLabelValues("conflict").Inc()
		writeJSON(w, http.StatusConflict, map[string]any{
			"error": apiError{Code: "version_conflict", Message: "somebody else decided this field in the meantime",
				RequestID: requestID(ctx)},
			"current": field})
		return
	}
	s.metrics.reviews.WithLabelValues(d.action).Inc()
	writeJSON(w, http.StatusOK, map[string]any{"field": field, "finished": finished})
}

func auditValue(field string, v []byte) []byte {
	b, _ := json.Marshal(map[string]json.RawMessage{field: rawOrNull(v)})
	return b
}

// loadField reads one field in the shape of the result endpoint.
func (s *Server) loadField(r *http.Request, docID, subID, field string) (f fieldDTO, err error) {
	ctx := r.Context()
	tenant := principal(ctx).TenantID
	err = s.db.InTenant(ctx, tenant, func(q *store.Queries) error {
		subs, err := loadSubDocuments(ctx, q, tenant, docID)
		for _, d := range subs {
			if d.ID == subID {
				f = d.Fields[field]
			}
		}
		return err
	})
	return f, err
}

// handleSignOff confirms that a person looked at the flags that are about the document as a whole.
func (s *Server) handleSignOff(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	p := principal(ctx)
	id := r.PathValue("id")
	var in struct {
		Version int32 `json:"version"`
	}
	if !readJSON(w, r, &in) {
		return
	}
	var finished bool
	err := s.db.InTenant(ctx, p.TenantID, func(q *store.Queries) error {
		doc, err := q.LockDocumentOfSubDocument(ctx, store.LockDocumentOfSubDocumentParams{TenantID: p.TenantID, ID: id})
		if err != nil {
			return err
		}
		sub, err := q.GetSubDocument(ctx, store.GetSubDocumentParams{TenantID: p.TenantID, ID: id})
		if err != nil {
			return err
		}
		switch {
		case sub.Version != in.Version:
			return errConflict
		case doc.Status != needsReview:
			return errNotOpen
		case len(sub.SignOffReasons) == 0 || sub.SignedOffAt.Valid:
			return errNoSignOff
		}
		// Signing off says "this document is right now", so the open fields come first.
		rows, err := q.ListExtractionsForDocument(ctx, store.ListExtractionsForDocumentParams{TenantID: p.TenantID, DocumentID: doc.ID})
		if err != nil {
			return err
		}
		for _, f := range rows {
			if f.SubDocumentID == id && f.Route.String == needsReview && !f.FinalSource.Valid {
				return errFieldsOpen
			}
		}
		n, err := q.SignOffSubDocument(ctx, store.SignOffSubDocumentParams{TenantID: p.TenantID, ID: id,
			SignedOffBy: pgtype.Text{String: p.ActorID, Valid: true}, Version: in.Version})
		if err != nil {
			return err
		}
		if n != 1 {
			return errConflict
		}
		after, _ := json.Marshal(map[string]any{"reasons": sub.SignOffReasons})
		if err := q.InsertAudit(ctx, store.InsertAuditParams{TenantID: p.TenantID, ActorType: p.ActorType, ActorID: p.ActorID,
			Action: "review.sign_off", TargetType: "sub_document", TargetID: id, After: after, Ip: s.clientIP(r)}); err != nil {
			return err
		}
		finished, err = q.FinishDocument(ctx, doc.ID)
		return err
	})
	if errors.Is(err, errConflict) {
		s.metrics.reviews.WithLabelValues("conflict").Inc()
		writeError(w, r, http.StatusConflict, "version_conflict", "somebody else signed this document off in the meantime")
		return
	}
	if err != nil {
		s.reviewError(w, r, "sign off", err)
		return
	}
	s.metrics.reviews.WithLabelValues("sign_off").Inc()
	writeJSON(w, http.StatusOK, map[string]any{"finished": finished})
}

// handlePageImage serves the page as the pipeline saw it: evidence boxes are in its coordinates.
func (s *Server) handlePageImage(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	p := principal(ctx)
	id := r.PathValue("id")
	name, isPNG := strings.CutSuffix(r.PathValue("file"), ".png")
	n, err := strconv.ParseInt(name, 10, 32)
	if !isPNG || err != nil || n < 1 || !ids.HasPrefix(id, ids.Document) {
		writeError(w, r, http.StatusNotFound, "not_found", "page not found")
		return
	}
	var key pgtype.Text
	err = s.db.InTenant(ctx, p.TenantID, func(q *store.Queries) (err error) {
		if _, err = q.GetDocument(ctx, store.GetDocumentParams{TenantID: p.TenantID, ID: id}); err != nil {
			return err
		}
		key, err = q.GetPageImageKey(ctx, store.GetPageImageKeyParams{TenantID: p.TenantID, DocumentID: id, PageNo: int32(n)})
		return err
	})
	if errors.Is(err, pgx.ErrNoRows) || (err == nil && !key.Valid) {
		writeError(w, r, http.StatusNotFound, "not_found", "page not found")
		return
	}
	if err != nil {
		s.internalError(w, r, "page image", err)
		return
	}
	body, size, err := s.blob.Get(ctx, key.String)
	if err != nil {
		s.internalError(w, r, "read page image", err)
		return
	}
	defer body.Close()
	h := w.Header()
	h.Set("Content-Type", "image/png")
	h.Set("Content-Length", strconv.FormatInt(size, 10))
	h.Set("X-Content-Type-Options", "nosniff")
	// Only this browser may keep it, and only for the length of a review.
	h.Set("Cache-Control", "private, max-age=600")
	w.WriteHeader(http.StatusOK)
	_, _ = io.Copy(w, body)
}
