package httpapi

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgtype"

	"paperproof/api/internal/ids"
	"paperproof/api/internal/queue"
	"paperproof/api/internal/store"
	"paperproof/api/internal/telemetry"
)

const (
	maxQuestion         = 500 // characters
	maxScopeDocuments   = 50
	maxPendingQuestions = 20 // per tenant: one of them must not block the others
	questionPriority    = 10
	// The answer when no passage supports one. It is said plainly, never guessed around.
	notFoundMessage = "Not found in the provided documents."
)

// How long POST waits before it answers 202 and leaves the rest to GET. Variables for the tests.
var (
	questionWait = 20 * time.Second
	questionPoll = 150 * time.Millisecond
)

type questionScope struct {
	DocumentIDs  []string `json:"document_ids,omitempty"`
	DocType      string   `json:"doc_type,omitempty"`
	Counterparty string   `json:"counterparty,omitempty"`
	DateFrom     string   `json:"date_from,omitempty"`
	DateTo       string   `json:"date_to,omitempty"`
}

type citationDTO struct {
	DocumentID    string          `json:"document_id"`
	SubDocumentID string          `json:"sub_document_id"`
	Filename      string          `json:"filename"`
	DocType       string          `json:"doc_type"`
	Quote         string          `json:"quote"`
	Highlight     *string         `json:"highlight"` // the short answer, a part of quote
	Part          string          `json:"part"`
	SectionPath   []string        `json:"section_path"`
	Places        json.RawMessage `json:"places"` // [{block_id, page, bbox}]
	Score         float32         `json:"score"`
}

type questionDTO struct {
	ID         string          `json:"id"`
	Question   string          `json:"question"`
	Scope      json.RawMessage `json:"scope"`
	Status     string          `json:"status"` // pending | answered | not_found | failed
	Answer     *string         `json:"answer"`
	Citations  []citationDTO   `json:"citations"`
	Unsearched int64           `json:"unsearched_documents"` // not in the index, so not in the answer
	CreatedAt  time.Time       `json:"created_at"`
	FinishedAt *time.Time      `json:"finished_at"`
}

// parseScope checks what a client may ask about. It returns an error message for the client.
func parseScope(sc *questionScope) string {
	if len(sc.DocumentIDs) > maxScopeDocuments {
		return "at most 50 document_ids"
	}
	for _, id := range sc.DocumentIDs {
		if !ids.HasPrefix(id, ids.Document) {
			return "document_ids holds something that is not a document id"
		}
	}
	switch sc.DocType {
	case "", "invoice", "receipt", "contract", "other":
	default:
		return "doc_type must be invoice, receipt, contract or other"
	}
	if sc.Counterparty = strings.TrimSpace(sc.Counterparty); len(sc.Counterparty) > 200 {
		return "counterparty is too long"
	}
	for _, d := range []string{sc.DateFrom, sc.DateTo} {
		if _, err := time.Parse(time.DateOnly, d); d != "" && err != nil {
			return "dates must be YYYY-MM-DD"
		}
	}
	return ""
}

var (
	errTooManyPending = errors.New("too many pending questions")
	errNotIndexed     = errors.New("not indexed")
)

// handleAsk stores the question as a job for the worker and waits for the answer.
func (s *Server) handleAsk(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	p := principal(ctx)
	var in struct {
		Question string `json:"question"`
		questionScope
	}
	if !readJSON(w, r, &in) {
		return
	}
	in.Question = strings.Join(strings.Fields(strings.ToValidUTF8(strings.ReplaceAll(in.Question, "\x00", ""), "")), " ")
	if n := utf8.RuneCountInString(in.Question); n == 0 || n > maxQuestion {
		writeError(w, r, http.StatusUnprocessableEntity, "bad_question", "question must have between 1 and 500 characters")
		return
	}
	if msg := parseScope(&in.questionScope); msg != "" {
		writeError(w, r, http.StatusUnprocessableEntity, "bad_scope", msg)
		return
	}
	scope, err := json.Marshal(in.questionScope)
	if err != nil {
		s.internalError(w, r, "ask", err)
		return
	}
	id := ids.New(ids.Question)
	err = s.db.InTenant(ctx, p.TenantID, func(q *store.Queries) error {
		pending, err := q.CountPendingQuestions(ctx, p.TenantID)
		if err != nil {
			return err
		}
		if pending >= maxPendingQuestions {
			return errTooManyPending
		}
		if want := unique(in.DocumentIDs); len(want) > 0 {
			docs, err := q.SearchableDocuments(ctx, store.SearchableDocumentsParams{TenantID: p.TenantID, Ids: want})
			if err != nil {
				return err
			}
			if len(docs) != len(want) {
				return pgx.ErrNoRows
			}
			for _, d := range docs {
				if d.IndexStatus.String != "ready" {
					return errNotIndexed
				}
			}
		}
		if err := q.InsertQuestion(ctx, store.InsertQuestionParams{ID: id, TenantID: p.TenantID, ActorType: p.ActorType,
			ActorID: p.ActorID, Question: in.Question, Scope: scope}); err != nil {
			return err
		}
		input, _ := json.Marshal(map[string]string{"question_id": id})
		tp := telemetry.Traceparent(ctx)
		_, err = q.InsertJob(ctx, store.InsertJobParams{ID: ids.New(ids.Job), TenantID: p.TenantID, Type: queue.TypeQA,
			Priority: questionPriority, IdempotencyKey: queue.IdempotencyKey(queue.TypeQA, id), Input: input,
			Versions: []byte("{}"), Traceparent: pgtype.Text{String: tp, Valid: tp != ""}})
		return err
	})
	switch {
	case errors.Is(err, errTooManyPending):
		tooMany(w, r, 5*time.Second, "too many questions are waiting for an answer")
		return
	case errors.Is(err, pgx.ErrNoRows):
		writeError(w, r, http.StatusNotFound, "not_found", "a document of document_ids does not exist")
		return
	case errors.Is(err, errNotIndexed):
		writeError(w, r, http.StatusConflict, "not_searchable", "a document of document_ids is not searchable yet, or could not be read")
		return
	case err != nil:
		s.internalError(w, r, "ask", err)
		return
	}

	deadline := time.Now().Add(questionWait)
	for {
		d, err := s.loadQuestion(ctx, p.TenantID, id)
		if err != nil {
			if ctx.Err() == nil { // else the client is gone; the answer stays for GET
				s.internalError(w, r, "ask", err)
			}
			return
		}
		if d.Status != "pending" {
			writeJSON(w, http.StatusOK, d)
			return
		}
		if time.Now().After(deadline) {
			w.Header().Set("Location", "/v1/questions/"+id)
			writeJSON(w, http.StatusAccepted, d)
			return
		}
		select {
		case <-ctx.Done():
			return
		case <-time.After(questionPoll):
		}
	}
}

func (s *Server) handleGetQuestion(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	d, err := s.loadQuestion(ctx, principal(ctx).TenantID, r.PathValue("id"))
	if errors.Is(err, pgx.ErrNoRows) {
		writeError(w, r, http.StatusNotFound, "not_found", "question not found")
		return
	}
	if err != nil {
		s.internalError(w, r, "question", err)
		return
	}
	writeJSON(w, http.StatusOK, d)
}

func (s *Server) loadQuestion(ctx context.Context, tenant, id string) (d questionDTO, err error) {
	err = s.db.InTenant(ctx, tenant, func(q *store.Queries) error {
		row, err := q.GetQuestion(ctx, store.GetQuestionParams{TenantID: tenant, ID: id})
		if err != nil {
			return err
		}
		d = questionDTO{ID: row.ID, Question: row.Question, Scope: row.Scope, Status: row.Status, Answer: textPtr(row.Answer),
			Citations: []citationDTO{}, CreatedAt: row.CreatedAt.Time, FinishedAt: tsPtr(row.FinishedAt)}
		if row.Status == "pending" {
			return nil
		}
		cites, err := q.ListCitations(ctx, store.ListCitationsParams{TenantID: tenant, QuestionID: id})
		if err != nil {
			return err
		}
		for _, c := range cites {
			d.Citations = append(d.Citations, citationDTO{DocumentID: c.DocumentID, SubDocumentID: c.SubDocumentID,
				Filename: c.OriginalFilename, DocType: c.DocType, Quote: c.Quote, Highlight: textPtr(c.Highlight), Part: c.Part,
				SectionPath: c.SectionPath, Places: c.Places, Score: c.Score})
		}
		// An answer whose documents have been deleted may not live on without them.
		if row.Status == "answered" && len(cites) == 0 {
			d.Status, d.Answer = "not_found", nil
		}
		if d.Status == "not_found" {
			msg := notFoundMessage
			d.Answer = &msg
		}
		var sc questionScope
		if json.Unmarshal(row.Scope, &sc) == nil && len(sc.DocumentIDs) == 0 {
			d.Unsearched, err = q.CountUnsearchable(ctx, tenant)
		}
		return err
	})
	return d, err
}

func unique(in []string) []string {
	seen, out := map[string]bool{}, []string{}
	for _, s := range in {
		if !seen[s] {
			seen[s] = true
			out = append(out, s)
		}
	}
	return out
}
