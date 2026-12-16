package httpapi

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"time"

	"github.com/jackc/pgx/v5"

	"paperproof/api/internal/ids"
	"paperproof/api/internal/store"
)

// reviewDTO is what a person decided about a field.
type reviewDTO struct {
	State    string          `json:"state"` // accepted | corrected | not_present
	By       string          `json:"by"`
	ByName   string          `json:"by_name"`
	At       *time.Time      `json:"at"`
	Original json.RawMessage `json:"original"` // the value of the pipeline
}

type fieldDTO struct {
	ID         string          `json:"id"`
	Version    int32           `json:"version"` // send it back with a review
	Value      json.RawMessage `json:"value"`
	RawValue   json.RawMessage `json:"raw_value"`
	Status     string          `json:"status"`
	Confidence *float32        `json:"confidence"` // null: not calibrated for this pipeline version
	Route      *string         `json:"route"`      // auto_accepted | needs_review
	Reasons    []string        `json:"review_reasons"`
	// Settled fields have a final value: accepted by the threshold or decided by a person.
	Settled  bool            `json:"settled"`
	Review   *reviewDTO      `json:"review"`
	Problems []string        `json:"problems"`
	Evidence json.RawMessage `json:"evidence"`
	// Contracts: the part of the file the value is from, and the earlier text it replaced.
	Origin json.RawMessage `json:"origin"`
}

type flagDTO struct {
	Code     string          `json:"code"`
	Severity string          `json:"severity"`
	Message  string          `json:"message"`
	Fields   []string        `json:"fields"`
	Evidence json.RawMessage `json:"evidence"`
}

// signOffDTO: some findings are about the whole document. With reasons, a person must confirm it.
type signOffDTO struct {
	Reasons []string   `json:"reasons"`
	By      *string    `json:"by"`
	At      *time.Time `json:"at"`
}

// subDocumentDTO is one logical document: a file can hold several.
type subDocumentDTO struct {
	ID                string              `json:"id"`
	PageStart         int32               `json:"page_start"`
	PageEnd           int32               `json:"page_end"`
	DocType           string              `json:"doc_type"`
	DocTypeConfidence float32             `json:"doc_type_confidence"`
	DocTypeSource     string              `json:"doc_type_source"`
	Status            string              `json:"status"`
	SignOff           signOffDTO          `json:"sign_off"`
	Version           int32               `json:"version"` // send it back with a sign-off
	PipelineVersions  json.RawMessage     `json:"pipeline_versions"`
	Fields            map[string]fieldDTO `json:"fields"`
	LineItems         []json.RawMessage   `json:"line_items"`
	Flags             []flagDTO           `json:"flags"`
	Structure         json.RawMessage     `json:"structure"` // contracts: agreement, exhibits, amendments
}

// rawOrNull keeps SQL NULL visible as JSON null (an empty RawMessage does not marshal).
func rawOrNull(b []byte) json.RawMessage {
	if b == nil {
		return json.RawMessage("null")
	}
	return b
}

// resultReady: `needs_review` has a result that is not final yet. `validated` is how documents
// ended before scoring existed (M7).
func resultReady(status string) bool {
	return status == "finalized" || status == needsReview || status == "validated"
}

func toField(f store.ListExtractionsForDocumentRow) fieldDTO {
	d := fieldDTO{ID: f.ID, Version: f.Version, Value: rawOrNull(f.Value), RawValue: rawOrNull(f.RawValue), Status: f.Status,
		Problems: f.Problems, Evidence: f.Evidence, Origin: rawOrNull(f.Origin), Route: textPtr(f.Route),
		Reasons: f.ReviewReasons, Settled: f.FinalSource.Valid}
	if f.Confidence.Valid {
		d.Confidence = &f.Confidence.Float32
	}
	if f.ReviewAction != "" {
		state := map[string]string{actionAccept: "accepted", actionEdit: "corrected", actionNotPresent: "not_present"}[f.ReviewAction]
		d.Review = &reviewDTO{State: state, By: f.ReviewerID, ByName: f.ReviewerName, At: tsPtr(f.ReviewedAt),
			Original: rawOrNull(f.Value)}
	}
	if f.FinalSource.Valid { // a person's word counts for the status too
		d.Value = rawOrNull(f.FinalValue)
		if d.Status = "found"; f.FinalValue == nil {
			d.Status = "not_found"
		}
	}
	return d
}

func loadSubDocuments(ctx context.Context, q *store.Queries, tenant, doc string) ([]*subDocumentDTO, error) {
	subs, err := q.ListSubDocuments(ctx, store.ListSubDocumentsParams{TenantID: tenant, DocumentID: doc})
	if err != nil {
		return nil, err
	}
	fields, err := q.ListExtractionsForDocument(ctx, store.ListExtractionsForDocumentParams{TenantID: tenant, DocumentID: doc})
	if err != nil {
		return nil, err
	}
	items, err := q.ListLineItemsForDocument(ctx, store.ListLineItemsForDocumentParams{TenantID: tenant, DocumentID: doc})
	if err != nil {
		return nil, err
	}
	flags, err := q.ListFlagsForDocument(ctx, store.ListFlagsForDocumentParams{TenantID: tenant, DocumentID: doc})
	if err != nil {
		return nil, err
	}
	out := make([]*subDocumentDTO, 0, len(subs))
	byID := make(map[string]*subDocumentDTO, len(subs))
	for _, s := range subs {
		d := &subDocumentDTO{
			ID: s.ID, PageStart: s.PageStart, PageEnd: s.PageEnd, DocType: s.DocType,
			DocTypeConfidence: s.DocTypeConfidence, DocTypeSource: s.DocTypeSource, PipelineVersions: s.Versions,
			Status: s.Status, Version: s.Version,
			SignOff: signOffDTO{Reasons: s.SignOffReasons, By: textPtr(s.SignedOffBy), At: tsPtr(s.SignedOffAt)},
			Fields:  map[string]fieldDTO{}, LineItems: []json.RawMessage{}, Flags: []flagDTO{}, Structure: s.Structure,
		}
		out, byID[s.ID] = append(out, d), d
	}
	// A re-run can replace sub-documents between these queries: skip rows of one not listed above.
	for _, f := range fields {
		if d := byID[f.SubDocumentID]; d != nil {
			d.Fields[f.Field] = toField(f)
		}
	}
	for _, l := range items {
		if d := byID[l.SubDocumentID]; d != nil {
			d.LineItems = append(d.LineItems, l.Fields)
		}
	}
	for _, f := range flags {
		if d := byID[f.SubDocumentID]; d != nil {
			d.Flags = append(d.Flags, flagDTO{Code: f.Code, Severity: f.Severity, Message: f.Message,
				Fields: f.Fields, Evidence: f.Evidence})
		}
	}
	return out, nil
}

// handleGetResult returns the extracted fields, line items and flags (409 until there are any), as JSON
// or, with ?format=csv, as a table.
func (s *Server) handleGetResult(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	p := principal(ctx)
	id := r.PathValue("id")
	if !ids.HasPrefix(id, ids.Document) {
		writeError(w, r, http.StatusNotFound, "not_found", "document not found")
		return
	}
	var doc store.Document
	var subs []*subDocumentDTO
	err := s.db.InTenant(ctx, p.TenantID, func(q *store.Queries) (err error) {
		if doc, err = q.GetDocument(ctx, store.GetDocumentParams{TenantID: p.TenantID, ID: id}); err != nil || !resultReady(doc.Status) {
			return err
		}
		subs, err = loadSubDocuments(ctx, q, p.TenantID, id)
		return err
	})
	if errors.Is(err, pgx.ErrNoRows) {
		writeError(w, r, http.StatusNotFound, "not_found", "document not found")
		return
	}
	if err != nil {
		s.internalError(w, r, "get result", err)
		return
	}
	if !resultReady(doc.Status) {
		writeError(w, r, http.StatusConflict, "not_ready", "there is no result yet (status: "+doc.Status+")")
		return
	}
	if r.URL.Query().Get("format") == "csv" {
		if err := writeResultCSV(w, doc.ID, subs); err != nil {
			s.log.Warn("csv export", "document_id", doc.ID, "err", err) // the headers are out already
		}
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"document_id": doc.ID, "status": doc.Status, "documents": subs})
}
