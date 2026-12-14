package httpapi

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime/multipart"
	"net/http"
	"os"
	"strconv"
	"syscall"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgtype"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/trace"

	"paperproof/api/internal/ids"
	"paperproof/api/internal/queue"
	"paperproof/api/internal/store"
	"paperproof/api/internal/telemetry"
	"paperproof/api/internal/upload"
)

// ---------------------------------------------------------------- DTOs

type documentDTO struct {
	ID               string     `json:"id"`
	Status           string     `json:"status"`
	StatusReason     *string    `json:"status_reason,omitempty"`
	OriginalFilename string     `json:"original_filename"`
	Mime             string     `json:"mime"`
	SizeBytes        int64      `json:"size_bytes"`
	SHA256           string     `json:"sha256"`
	PageCount        *int32     `json:"page_count,omitempty"`
	Language         *string    `json:"language,omitempty"`
	IRVersion        *string    `json:"ir_version,omitempty"`
	TraceID          *string    `json:"trace_id,omitempty"`
	CreatedAt        time.Time  `json:"created_at"`
	UpdatedAt        time.Time  `json:"updated_at"`
	FinalizedAt      *time.Time `json:"finalized_at,omitempty"`
}

type jobDTO struct {
	ID          string          `json:"id"`
	Type        string          `json:"type"`
	Status      string          `json:"status"`
	Attempts    int32           `json:"attempts"`
	MaxAttempts int32           `json:"max_attempts"`
	Error       json.RawMessage `json:"error,omitempty"`
	CreatedAt   time.Time       `json:"created_at"`
	StartedAt   *time.Time      `json:"started_at,omitempty"`
	FinishedAt  *time.Time      `json:"finished_at,omitempty"`
	DurationMs  *int32          `json:"duration_ms,omitempty"`
}

func textPtr(t pgtype.Text) *string {
	if !t.Valid {
		return nil
	}
	return &t.String
}

func tsPtr(t pgtype.Timestamptz) *time.Time {
	if !t.Valid {
		return nil
	}
	return &t.Time
}

func int4Ptr(i pgtype.Int4) *int32 {
	if !i.Valid {
		return nil
	}
	return &i.Int32
}

func toDocumentDTO(d store.Document) documentDTO {
	return documentDTO{
		ID: d.ID, Status: d.Status, StatusReason: textPtr(d.StatusReason),
		OriginalFilename: d.OriginalFilename, Mime: d.Mime, SizeBytes: d.SizeBytes, SHA256: d.Sha256,
		PageCount: int4Ptr(d.PageCount), Language: textPtr(d.Language), IRVersion: textPtr(d.IrVersion),
		TraceID:   textPtr(d.TraceID),
		CreatedAt: d.CreatedAt.Time, UpdatedAt: d.UpdatedAt.Time, FinalizedAt: tsPtr(d.FinalizedAt),
	}
}

type pageDTO struct {
	PageNo      int32   `json:"page_no"`
	Width       float64 `json:"width"`
	Height      float64 `json:"height"`
	Rotation    int16   `json:"rotation"`
	DeskewAngle float32 `json:"deskew_angle"`
	PageKind    string  `json:"page_kind"`
	Blank       bool    `json:"blank"`
	PageLabel   *string `json:"page_label,omitempty"`
}

func numF(n pgtype.Numeric) float64 {
	f, err := n.Float64Value()
	if err != nil || !f.Valid {
		return 0
	}
	return f.Float64
}

func toPageDTO(p store.ListPagesForDocumentRow) pageDTO {
	return pageDTO{
		PageNo: p.PageNo, Width: numF(p.Width), Height: numF(p.Height), Rotation: p.Rotation,
		DeskewAngle: p.DeskewAngle, PageKind: p.PageKind, Blank: p.Blank, PageLabel: textPtr(p.PageLabel),
	}
}

func toJobDTO(j store.ListJobsForDocumentRow) jobDTO {
	return jobDTO{
		ID: j.ID, Type: j.Type, Status: j.Status, Attempts: j.Attempts, MaxAttempts: j.MaxAttempts,
		Error: json.RawMessage(j.Error), CreatedAt: j.CreatedAt.Time, StartedAt: tsPtr(j.StartedAt),
		FinishedAt: tsPtr(j.FinishedAt), DurationMs: int4Ptr(j.DurationMs),
	}
}

// ---------------------------------------------------------------- upload

const multipartOverhead = 1 << 20

func (s *Server) handleUpload(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	p := principal(ctx)
	span := trace.SpanFromContext(ctx)
	span.SetAttributes(attribute.String("pp.tenant_id", p.TenantID))

	// Uploads are spooled to /tmp; bound concurrency so the spool cannot fill.
	release, ok := s.acquireUploadSlot()
	if !ok {
		w.Header().Set("Retry-After", "5")
		s.reject(w, r, http.StatusServiceUnavailable, "server_busy", "too many uploads in progress; retry shortly")
		return
	}
	defer release()

	var settings store.TenantSetting
	if err := s.db.InTenant(ctx, p.TenantID, func(q *store.Queries) (err error) {
		settings, err = q.GetTenantSettings(ctx, p.TenantID)
		return err
	}); err != nil {
		s.internalError(w, r, "load tenant settings", err)
		return
	}
	lim := upload.Limits{
		MaxBytes:       min(int64(settings.MaxFileMb), s.maxUploadMB) << 20,
		MaxPages:       int(settings.MaxPages),
		MaxImagePixels: settings.MaxImagePixels,
	}

	r.Body = http.MaxBytesReader(w, r.Body, lim.MaxBytes+multipartOverhead)
	mr, err := r.MultipartReader()
	if err != nil {
		s.reject(w, r, http.StatusBadRequest, "bad_request", "expected multipart/form-data with a 'file' field")
		return
	}
	part, err := nextFilePart(mr)
	if err != nil {
		if isMaxBytes(err) {
			s.reject(w, r, http.StatusRequestEntityTooLarge, "file_too_large", fmt.Sprintf("limit is %d bytes", lim.MaxBytes))
			return
		}
		s.reject(w, r, http.StatusBadRequest, "bad_request", "missing 'file' field")
		return
	}
	filename := sanitizeFilename(part.FileName())

	tmp, err := os.CreateTemp("", "pp-upload-*")
	if err != nil {
		s.internalError(w, r, "temp file", err)
		return
	}
	defer func() { _ = tmp.Close(); _ = os.Remove(tmp.Name()) }()

	hasher := sha256.New()
	n, err := io.Copy(io.MultiWriter(tmp, hasher), io.LimitReader(part, lim.MaxBytes+1))
	if err != nil {
		if isMaxBytes(err) {
			s.reject(w, r, http.StatusRequestEntityTooLarge, "file_too_large", fmt.Sprintf("limit is %d bytes", lim.MaxBytes))
			return
		}
		if errors.Is(err, syscall.ENOSPC) {
			s.log.Error("upload spool full", "err", err, "request_id", requestID(ctx))
			w.Header().Set("Retry-After", "30")
			s.reject(w, r, http.StatusServiceUnavailable, "server_busy", "upload storage temporarily full; retry shortly")
			return
		}
		s.reject(w, r, http.StatusBadRequest, "bad_request", "could not read upload")
		return
	}
	if _, err := tmp.Seek(0, io.SeekStart); err != nil {
		s.internalError(w, r, "seek", err)
		return
	}
	info, err := upload.Inspect(tmp, n, lim)
	var rj *upload.Rejection
	if errors.As(err, &rj) {
		s.reject(w, r, rj.Status, rj.Code, rj.Message)
		return
	} else if err != nil {
		s.internalError(w, r, "inspect", err)
		return
	}
	sum := hex.EncodeToString(hasher.Sum(nil))
	span.SetAttributes(attribute.String("pp.sha256", sum), attribute.String("pp.mime", info.Mime), attribute.Int64("pp.size_bytes", n))

	// Fast-path dedupe (edge case #1); the unique constraint below handles races.
	if doc, found, err := s.findBySHA(r, p.TenantID, sum); err != nil {
		s.internalError(w, r, "dedupe lookup", err)
		return
	} else if found {
		s.respondDeduplicated(w, doc)
		return
	}

	// Each document owns its files: deleting one can never take the file of another.
	docID := ids.New(ids.Document)
	rawKey := fmt.Sprintf("tenant/%s/documents/%s/raw", p.TenantID, docID)
	if err := s.blob.Put(ctx, rawKey, tmp, n, info.Mime); err != nil {
		s.internalError(w, r, "blob put", err)
		return
	}
	traceID := span.SpanContext().TraceID().String()
	var created store.Document
	dedup := false
	err = s.db.InTenant(ctx, p.TenantID, func(q *store.Queries) error {
		d, err := q.InsertDocument(ctx, store.InsertDocumentParams{
			ID: docID, TenantID: p.TenantID, Sha256: sum, OriginalFilename: filename, Mime: info.Mime,
			SizeBytes: n, RawKey: rawKey, TraceID: pgtype.Text{String: traceID, Valid: span.SpanContext().IsValid()},
		})
		if errors.Is(err, pgx.ErrNoRows) { // lost a race with an identical concurrent upload
			dedup = true
			created, err = q.GetDocumentBySHA(ctx, store.GetDocumentBySHAParams{TenantID: p.TenantID, Sha256: sum})
			return err
		}
		if err != nil {
			return err
		}
		created = d
		input, _ := json.Marshal(map[string]any{"raw_key": rawKey, "sha256": sum, "mime": info.Mime, "pages_probe": info.PagesProbe})
		versions, _ := json.Marshal(map[string]string{"stage": queue.StageVersions[queue.TypePreflight]})
		if _, err := q.InsertJob(ctx, store.InsertJobParams{
			ID: ids.New(ids.Job), TenantID: p.TenantID, DocumentID: pgtype.Text{String: docID, Valid: true},
			Type: queue.TypePreflight, IdempotencyKey: queue.IdempotencyKey(queue.TypePreflight, docID, sum),
			Input: input, Versions: versions,
			Traceparent: pgtype.Text{String: telemetry.Traceparent(ctx), Valid: true},
		}); err != nil && !errors.Is(err, pgx.ErrNoRows) {
			return err
		}
		after, _ := json.Marshal(map[string]any{"filename": filename, "sha256": sum, "mime": info.Mime, "size_bytes": n})
		return q.InsertAudit(ctx, store.InsertAuditParams{
			TenantID: p.TenantID, ActorType: p.ActorType, ActorID: p.ActorID, Action: "document.upload",
			TargetType: "document", TargetID: docID, After: after, Ip: s.clientIP(r),
		})
	})
	if err != nil || dedup { // no document refers to the file, so nothing would ever delete it
		if derr := s.blob.Delete(context.WithoutCancel(ctx), rawKey); derr != nil {
			s.log.Error("orphaned upload", "key", rawKey, "err", derr, "request_id", requestID(ctx))
		}
	}
	if err != nil {
		s.internalError(w, r, "insert document", err)
		return
	}
	if dedup {
		s.respondDeduplicated(w, created)
		return
	}
	s.metrics.uploads.WithLabelValues("created").Inc()
	w.Header().Set("Location", "/v1/documents/"+created.ID)
	writeJSON(w, http.StatusCreated, map[string]any{"document": toDocumentDTO(created), "deduplicated": false})
}

func (s *Server) findBySHA(r *http.Request, tenantID, sum string) (store.Document, bool, error) {
	var doc store.Document
	err := s.db.InTenant(r.Context(), tenantID, func(q *store.Queries) (err error) {
		doc, err = q.GetDocumentBySHA(r.Context(), store.GetDocumentBySHAParams{TenantID: tenantID, Sha256: sum})
		return err
	})
	if errors.Is(err, pgx.ErrNoRows) {
		return doc, false, nil
	}
	return doc, err == nil, err
}

func (s *Server) respondDeduplicated(w http.ResponseWriter, d store.Document) {
	s.metrics.uploads.WithLabelValues("deduplicated").Inc()
	w.Header().Set("Location", "/v1/documents/"+d.ID)
	writeJSON(w, http.StatusOK, map[string]any{"document": toDocumentDTO(d), "deduplicated": true})
}

func nextFilePart(mr *multipart.Reader) (*multipart.Part, error) {
	for {
		part, err := mr.NextPart()
		if err != nil {
			return nil, err
		}
		if part.FormName() == "file" {
			return part, nil
		}
		_ = part.Close()
	}
}

func isMaxBytes(err error) bool {
	var mbe *http.MaxBytesError
	return errors.As(err, &mbe)
}

func (s *Server) reject(w http.ResponseWriter, r *http.Request, status int, code, msg string) {
	s.metrics.uploads.WithLabelValues("rejected_" + code).Inc()
	writeError(w, r, status, code, msg)
}

func (s *Server) internalError(w http.ResponseWriter, r *http.Request, what string, err error) {
	s.log.Error(what, "err", err, "request_id", requestID(r.Context()))
	trace.SpanFromContext(r.Context()).RecordError(err)
	writeError(w, r, http.StatusInternalServerError, "internal", "internal server error")
}

// handleDeleteDocument removes a document for good. It is gone from every answer at once; its files
// and its text follow within minutes (worker/paperproof_worker/stages/retention.py).
func (s *Server) handleDeleteDocument(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	p := principal(ctx)
	id := r.PathValue("id")
	deleted := false
	if ids.HasPrefix(id, ids.Document) {
		if err := s.db.InTenant(ctx, p.TenantID, func(q *store.Queries) (err error) {
			deleted, err = q.DeleteDocument(ctx, store.DeleteDocumentParams{ID: id, ActorType: p.ActorType, ActorID: p.ActorID, Ip: s.clientIP(r)})
			return err
		}); err != nil {
			s.internalError(w, r, "delete document", err)
			return
		}
	}
	if !deleted {
		writeError(w, r, http.StatusNotFound, "not_found", "document not found")
		return
	}
	w.WriteHeader(http.StatusAccepted)
}

// ---------------------------------------------------------------- read

func (s *Server) handleGetDocument(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	p := principal(ctx)
	id := r.PathValue("id")
	if !ids.HasPrefix(id, ids.Document) {
		writeError(w, r, http.StatusNotFound, "not_found", "document not found")
		return
	}
	var doc store.Document
	var jobs []store.ListJobsForDocumentRow
	var pages []store.ListPagesForDocumentRow
	err := s.db.InTenant(ctx, p.TenantID, func(q *store.Queries) (err error) {
		if doc, err = q.GetDocument(ctx, store.GetDocumentParams{TenantID: p.TenantID, ID: id}); err != nil {
			return err
		}
		jobs, err = q.ListJobsForDocument(ctx, store.ListJobsForDocumentParams{
			TenantID: p.TenantID, DocumentID: pgtype.Text{String: id, Valid: true}})
		if err != nil {
			return err
		}
		pages, err = q.ListPagesForDocument(ctx, store.ListPagesForDocumentParams{TenantID: p.TenantID, DocumentID: id})
		return err
	})
	if errors.Is(err, pgx.ErrNoRows) {
		writeError(w, r, http.StatusNotFound, "not_found", "document not found")
		return
	}
	if err != nil {
		s.internalError(w, r, "get document", err)
		return
	}
	jd := make([]jobDTO, 0, len(jobs))
	for _, j := range jobs {
		jd = append(jd, toJobDTO(j))
	}
	pd := make([]pageDTO, 0, len(pages))
	for _, pg := range pages {
		pd = append(pd, toPageDTO(pg))
	}
	writeJSON(w, http.StatusOK, map[string]any{"document": toDocumentDTO(doc), "jobs": jd, "pages": pd})
}

// handleGetIR streams the document's IR v1 JSON (409 until parse has produced it).
func (s *Server) handleGetIR(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	p := principal(ctx)
	id := r.PathValue("id")
	if !ids.HasPrefix(id, ids.Document) {
		writeError(w, r, http.StatusNotFound, "not_found", "document not found")
		return
	}
	var doc store.Document
	err := s.db.InTenant(ctx, p.TenantID, func(q *store.Queries) (err error) {
		doc, err = q.GetDocument(ctx, store.GetDocumentParams{TenantID: p.TenantID, ID: id})
		return err
	})
	if errors.Is(err, pgx.ErrNoRows) {
		writeError(w, r, http.StatusNotFound, "not_found", "document not found")
		return
	}
	if err != nil {
		s.internalError(w, r, "get document", err)
		return
	}
	if !doc.IrKey.Valid {
		writeError(w, r, http.StatusConflict, "not_ready", "the document has not been parsed yet (status: "+doc.Status+")")
		return
	}
	body, size, err := s.blob.Get(ctx, doc.IrKey.String)
	if err != nil {
		s.internalError(w, r, "read IR", err)
		return
	}
	defer body.Close()
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Content-Length", strconv.FormatInt(size, 10))
	if doc.IrVersion.Valid {
		w.Header().Set("X-IR-Version", doc.IrVersion.String)
	}
	w.WriteHeader(http.StatusOK)
	_, _ = io.Copy(w, body)
}

func (s *Server) handleListDocuments(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	p := principal(ctx)
	limit := 50
	if v := r.URL.Query().Get("limit"); v != "" {
		n, err := strconv.Atoi(v)
		if err != nil || n < 1 || n > 200 {
			writeError(w, r, http.StatusBadRequest, "bad_request", "limit must be 1..200")
			return
		}
		limit = n
	}
	var docs []store.Document
	if err := s.db.InTenant(ctx, p.TenantID, func(q *store.Queries) (err error) {
		docs, err = q.ListDocuments(ctx, store.ListDocumentsParams{TenantID: p.TenantID, Limit: int32(limit)})
		return err
	}); err != nil {
		s.internalError(w, r, "list documents", err)
		return
	}
	out := make([]documentDTO, 0, len(docs))
	for _, d := range docs {
		out = append(out, toDocumentDTO(d))
	}
	writeJSON(w, http.StatusOK, map[string]any{"documents": out})
}
