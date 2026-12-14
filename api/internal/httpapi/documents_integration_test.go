package httpapi

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5/pgxpool"

	"paperproof/api/internal/auth"
	"paperproof/api/internal/blob"
	"paperproof/api/internal/ids"
	"paperproof/api/internal/store"
	"paperproof/api/internal/testdb"
)

type env struct {
	srv    *httptest.Server
	server *Server
	blob   *blob.Memory
	admin  *pgxpool.Pool
}

func newEnv(t *testing.T) *env {
	app, admin := testdb.New(t)
	mem := blob.NewMemory()
	s := New(Options{DB: &store.DB{Pool: app}, Blob: mem, Log: slog.New(slog.NewTextHandler(io.Discard, nil)), MaxUploadMB: 10})
	srv := httptest.NewServer(s.Handler())
	t.Cleanup(srv.Close)
	return &env{srv: srv, server: s, blob: mem, admin: admin}
}

// tenant creates a tenant + key directly (as ppctl does) and returns the key, which may do everything.
func (e *env) tenant(t *testing.T, rateLimit int) (tenantID, key string) {
	t.Helper()
	tenantID = ids.New(ids.Tenant)
	e.exec(t, "INSERT INTO tenants (id, name) VALUES ($1, 't')", tenantID)
	e.exec(t, "INSERT INTO tenant_settings (tenant_id) VALUES ($1)", tenantID)
	return tenantID, e.key(t, tenantID, rateLimit, roleScopes["admin"]...)
}

func (e *env) key(t *testing.T, tenantID string, rateLimit int, scopes ...string) string {
	t.Helper()
	full, prefix, hash, err := auth.GenerateAPIKey()
	if err != nil {
		t.Fatal(err)
	}
	e.exec(t, `INSERT INTO api_keys (id, tenant_id, prefix, key_hash, name, rate_limit_per_min, scopes)
		VALUES ($1,$2,$3,$4,'k',$5,$6)`, ids.New(ids.APIKey), tenantID, prefix, hash, rateLimit, scopes)
	return full
}

func (e *env) upload(t *testing.T, key, filename string, data []byte) (*http.Response, map[string]any) {
	t.Helper()
	var body bytes.Buffer
	mw := multipart.NewWriter(&body)
	fw, _ := mw.CreateFormFile("file", filename)
	_, _ = fw.Write(data)
	_ = mw.Close()
	req, _ := http.NewRequest(http.MethodPost, e.srv.URL+"/v1/documents", &body)
	req.Header.Set("Content-Type", mw.FormDataContentType())
	if key != "" {
		req.Header.Set("Authorization", "Bearer "+key)
	}
	return do(t, req)
}

func (e *env) get(t *testing.T, key, path string) (*http.Response, map[string]any) {
	req, _ := http.NewRequest(http.MethodGet, e.srv.URL+path, nil)
	req.Header.Set("Authorization", "Bearer "+key)
	return do(t, req)
}

func do(t *testing.T, req *http.Request) (*http.Response, map[string]any) {
	t.Helper()
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	var out map[string]any
	_ = json.NewDecoder(resp.Body).Decode(&out)
	return resp, out
}

func pdf(tag string) []byte {
	return []byte(fmt.Sprintf("%%PDF-1.4\n%% %s\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"+
		"2 0 obj\n<< /Type /Pages /Kids [] /Count 1 >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%%%EOF\n", tag))
}

func TestUploadCreatesDocumentJobAndAudit(t *testing.T) {
	e := newEnv(t)
	tenantID, key := e.tenant(t, 600)
	resp, body := e.upload(t, key, "../../etc/invoice.pdf", pdf("a"))
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("status %d: %v", resp.StatusCode, body)
	}
	doc := body["document"].(map[string]any)
	id := doc["id"].(string)
	if doc["original_filename"] != "invoice.pdf" || doc["status"] != "received" || body["deduplicated"] != false {
		t.Fatalf("unexpected doc %v", body)
	}
	if resp.Header.Get("Location") != "/v1/documents/"+id {
		t.Fatalf("location %q", resp.Header.Get("Location"))
	}
	if len(e.blob.Objects) != 1 {
		t.Fatalf("objects %v", len(e.blob.Objects))
	}
	for k := range e.blob.Objects {
		want := fmt.Sprintf("tenant/%s/documents/%s/raw", tenantID, id)
		if k != want {
			t.Fatalf("key %q want %q", k, want)
		}
	}
	var jobType, jobStatus string
	if err := e.admin.QueryRow(context.Background(),
		"SELECT type, status FROM jobs WHERE document_id = $1", id).Scan(&jobType, &jobStatus); err != nil {
		t.Fatal(err)
	}
	if jobType != "preflight" || jobStatus != "queued" {
		t.Fatalf("job %s/%s", jobType, jobStatus)
	}
	var audits int
	_ = e.admin.QueryRow(context.Background(), "SELECT count(*) FROM audit_log WHERE target_id = $1", id).Scan(&audits)
	if audits != 1 {
		t.Fatalf("audit rows %d", audits)
	}

	resp, body = e.get(t, key, "/v1/documents/"+id)
	if resp.StatusCode != 200 || len(body["jobs"].([]any)) != 1 {
		t.Fatalf("get: %d %v", resp.StatusCode, body)
	}
}

func TestDuplicateUploadIsDeduplicated(t *testing.T) {
	e := newEnv(t)
	_, key := e.tenant(t, 600)
	_, first := e.upload(t, key, "a.pdf", pdf("dup"))
	resp, second := e.upload(t, key, "renamed.pdf", pdf("dup"))
	if resp.StatusCode != http.StatusOK || second["deduplicated"] != true {
		t.Fatalf("status %d %v", resp.StatusCode, second)
	}
	if first["document"].(map[string]any)["id"] != second["document"].(map[string]any)["id"] {
		t.Fatal("dedupe returned a different document")
	}
	var jobs int
	_ = e.admin.QueryRow(context.Background(), "SELECT count(*) FROM jobs").Scan(&jobs)
	if jobs != 1 {
		t.Fatalf("jobs %d", jobs)
	}
}

func TestTenantIsolation(t *testing.T) {
	e := newEnv(t)
	_, keyA := e.tenant(t, 600)
	_, keyB := e.tenant(t, 600)
	_, a := e.upload(t, keyA, "a.pdf", pdf("iso"))
	id := a["document"].(map[string]any)["id"].(string)
	if resp, _ := e.get(t, keyB, "/v1/documents/"+id); resp.StatusCode != http.StatusNotFound {
		t.Fatalf("tenant B saw tenant A's document: %d", resp.StatusCode)
	}
	_, list := e.get(t, keyB, "/v1/documents")
	if n := len(list["documents"].([]any)); n != 0 {
		t.Fatalf("tenant B lists %d docs", n)
	}
	// Same bytes uploaded by tenant B are a new document, not a cross-tenant dedupe.
	resp, b := e.upload(t, keyB, "a.pdf", pdf("iso"))
	if resp.StatusCode != http.StatusCreated || b["document"].(map[string]any)["id"] == id {
		t.Fatalf("cross-tenant dedupe: %d %v", resp.StatusCode, b)
	}
}

func TestUploadRejections(t *testing.T) {
	e := newEnv(t)
	_, key := e.tenant(t, 600)
	cases := []struct {
		name   string
		key    string
		data   []byte
		status int
		code   string
	}{
		{"no key", "", pdf("x"), 401, "unauthenticated"},
		{"bad key", "pp_abcdefgh_" + string(bytes.Repeat([]byte("A"), 43)), pdf("x"), 401, "unauthenticated"},
		{"disguised exe", key, append([]byte("MZ"), make([]byte, 64)...), 415, "unsupported_type"},
		{"too large", key, append(pdf("big"), make([]byte, 11<<20)...), 413, "file_too_large"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			resp, body := e.upload(t, tc.key, "f.pdf", tc.data)
			if resp.StatusCode != tc.status {
				t.Fatalf("status %d want %d: %v", resp.StatusCode, tc.status, body)
			}
			if got := body["error"].(map[string]any)["code"]; got != tc.code {
				t.Fatalf("code %v want %s", got, tc.code)
			}
		})
	}
	if len(e.blob.Objects) != 0 {
		t.Fatal("rejected uploads must not be stored")
	}
}

func TestRevokedKeyRejected(t *testing.T) {
	e := newEnv(t)
	tenantID, key := e.tenant(t, 600)
	if _, err := e.admin.Exec(context.Background(), "UPDATE api_keys SET revoked_at = now() WHERE tenant_id = $1", tenantID); err != nil {
		t.Fatal(err)
	}
	if resp, _ := e.get(t, key, "/v1/documents"); resp.StatusCode != http.StatusUnauthorized {
		t.Fatalf("revoked key got %d", resp.StatusCode)
	}
}

func TestRateLimit(t *testing.T) {
	e := newEnv(t)
	_, key := e.tenant(t, 1) // burst floor is 5
	var limited bool
	for range 10 {
		resp, _ := e.get(t, key, "/v1/documents")
		if resp.StatusCode == http.StatusTooManyRequests {
			limited = resp.Header.Get("Retry-After") != ""
			break
		}
	}
	if !limited {
		t.Fatal("expected 429 with Retry-After")
	}
}

func TestUploadBusyReturns503(t *testing.T) {
	e := newEnv(t)
	_, key := e.tenant(t, 600)
	// Occupy every slot, as concurrent in-flight uploads would.
	for {
		if _, ok := e.server.acquireUploadSlot(); !ok {
			break
		}
	}
	resp, body := e.upload(t, key, "a.pdf", pdf("busy"))
	if resp.StatusCode != http.StatusServiceUnavailable || resp.Header.Get("Retry-After") == "" {
		t.Fatalf("status %d %v", resp.StatusCode, body)
	}
	if body["error"].(map[string]any)["code"] != "server_busy" {
		t.Fatalf("body %v", body)
	}
}

func TestReuploadAfterSoftDeleteCreatesNewDocument(t *testing.T) {
	e := newEnv(t)
	_, key := e.tenant(t, 600)
	_, first := e.upload(t, key, "a.pdf", pdf("deleted"))
	oldID := first["document"].(map[string]any)["id"].(string)
	if _, err := e.admin.Exec(context.Background(), "UPDATE documents SET deleted_at = now() WHERE id = $1", oldID); err != nil {
		t.Fatal(err)
	}
	resp, second := e.upload(t, key, "a.pdf", pdf("deleted"))
	if resp.StatusCode != http.StatusCreated || second["deduplicated"] != false {
		t.Fatalf("status %d %v", resp.StatusCode, second)
	}
	if second["document"].(map[string]any)["id"] == oldID {
		t.Fatal("re-upload resolved to the soft-deleted document")
	}
}

func TestReadyzHidesErrorDetails(t *testing.T) {
	app, _ := testdb.New(t)
	s := New(Options{DB: &store.DB{Pool: app}, Blob: &failingBlob{}, Log: slog.New(slog.NewTextHandler(io.Discard, nil))})
	srv := httptest.NewServer(s.Handler())
	defer srv.Close()
	resp, err := http.Get(srv.URL + "/readyz")
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	b, _ := io.ReadAll(resp.Body)
	if resp.StatusCode != http.StatusServiceUnavailable {
		t.Fatalf("status %d", resp.StatusCode)
	}
	if strings.Contains(string(b), "172.18") || strings.Contains(string(b), "refused") {
		t.Fatalf("readyz leaked details: %s", b)
	}
	if !strings.Contains(string(b), `"object_storage":"fail"`) || !strings.Contains(string(b), `"postgres":"ok"`) {
		t.Fatalf("readyz body: %s", b)
	}
}

func TestDocumentPagesAndIR(t *testing.T) {
	e := newEnv(t)
	tenantID, key := e.tenant(t, 1000)
	resp, body := e.upload(t, key, "a.pdf", pdf("ir"))
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("upload %d %v", resp.StatusCode, body)
	}
	id := body["document"].(map[string]any)["id"].(string)

	// Before parse: no pages, IR not ready.
	resp, _ = e.get(t, key, "/v1/documents/"+id+"/ir")
	if resp.StatusCode != http.StatusConflict {
		t.Fatalf("IR before parse: %d", resp.StatusCode)
	}

	// Simulate the worker's preflight + parse outputs.
	ctx := context.Background()
	irKey := "tenant/" + tenantID + "/documents/" + id + "/parse/x/ir.v1.json"
	e.blob.Objects[irKey] = []byte(`{"ir_version":"1.0","blocks":[]}`)
	for _, q := range []string{
		`INSERT INTO pages (document_id, page_no, tenant_id, width, height, rotation, page_kind, blank)
		 VALUES ($1, 1, $2, 595.28, 841.89, 90, 'scanned', false), ($1, 2, $2, 595.28, 841.89, 0, 'native_text', true)`,
		`UPDATE documents SET status = 'parsed', ir_key = $3, ir_version = '1.0', language = 'en' WHERE id = $1 AND tenant_id = $2`,
	} {
		args := []any{id, tenantID}
		if strings.Contains(q, "$3") {
			args = append(args, irKey)
		}
		if _, err := e.admin.Exec(ctx, q, args...); err != nil {
			t.Fatal(err)
		}
	}

	resp, body = e.get(t, key, "/v1/documents/"+id)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("get %d", resp.StatusCode)
	}
	pages := body["pages"].([]any)
	if len(pages) != 2 {
		t.Fatalf("pages %v", pages)
	}
	p1 := pages[0].(map[string]any)
	if p1["page_kind"] != "scanned" || p1["rotation"].(float64) != 90 || p1["width"].(float64) != 595.28 {
		t.Fatalf("page 1 %v", p1)
	}
	if doc := body["document"].(map[string]any); doc["language"] != "en" || doc["ir_version"] != "1.0" {
		t.Fatalf("doc %v", doc)
	}

	resp, ir := e.get(t, key, "/v1/documents/"+id+"/ir")
	if resp.StatusCode != http.StatusOK || ir["ir_version"] != "1.0" || resp.Header.Get("X-IR-Version") != "1.0" {
		t.Fatalf("IR %d %v", resp.StatusCode, ir)
	}

	// Another tenant cannot read it.
	_, other := e.tenant(t, 1000)
	resp, _ = e.get(t, other, "/v1/documents/"+id+"/ir")
	if resp.StatusCode != http.StatusNotFound {
		t.Fatalf("cross-tenant IR %d", resp.StatusCode)
	}
}

func TestDocumentResult(t *testing.T) {
	e := newEnv(t)
	tenantID, key := e.tenant(t, 1000)
	resp, body := e.upload(t, key, "a.pdf", pdf("result"))
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("upload %d %v", resp.StatusCode, body)
	}
	id := body["document"].(map[string]any)["id"].(string)
	path := "/v1/documents/" + id + "/result"
	if resp, _ = e.get(t, key, path); resp.StatusCode != http.StatusConflict {
		t.Fatalf("result before validate: %d", resp.StatusCode)
	}

	// Simulate the worker's classify + validate outputs: an invoice and an unreadable page.
	ctx := context.Background()
	sub := "sub_" + id
	exec := func(q string, args ...any) {
		t.Helper()
		if _, err := e.admin.Exec(ctx, q, args...); err != nil {
			t.Fatal(err)
		}
	}
	exec(`INSERT INTO sub_documents (id, tenant_id, document_id, page_start, page_end, doc_type, doc_type_confidence, versions)
		VALUES ($1, $3, $4, 1, 2, 'invoice', 0.98, '{"extractor":"x"}'), ($2, $3, $4, 3, 3, 'other', 0, '{}')`,
		sub, sub+"b", tenantID, id)
	exec(`INSERT INTO extractions (id, tenant_id, sub_document_id, field, value, raw_value, status, problems, evidence)
		VALUES ('e1' || $1, $2, $1, 'total_amount', '{"amount":"72.00","currency":"GBP"}', '"72.00"', 'found', '{}', '[{"page":1}]'),
		       ('e2' || $1, $2, $1, 'po_number', NULL, NULL, 'not_found', '{}', '[]')`, sub, tenantID)
	exec(`INSERT INTO line_items (sub_document_id, row_no, tenant_id, fields)
		VALUES ($1, 2, $2, '{"description":"b"}'), ($1, 1, $2, '{"description":"a"}')`, sub, tenantID)
	exec(`INSERT INTO flags (id, tenant_id, sub_document_id, code, severity, message, rule_version)
		VALUES ('f' || $1, $2, $1, 'TOTAL_MISMATCH', 'high', 'm', 'v')`, sub, tenantID)
	exec(`UPDATE sub_documents SET structure = '[{"kind":"agreement","precedence":1}]' WHERE id = $1`, sub)
	exec(`UPDATE extractions SET origin = '{"kind":"amendment","page":2}' WHERE id = 'e1' || $1`, sub)
	exec(`UPDATE documents SET status = 'validated' WHERE id = $1`, id)

	resp, body = e.get(t, key, path)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("result %d %v", resp.StatusCode, body)
	}
	docs := body["documents"].([]any)
	if len(docs) != 2 {
		t.Fatalf("documents %v", docs)
	}
	inv, other := docs[0].(map[string]any), docs[1].(map[string]any)
	fields := inv["fields"].(map[string]any)
	total, po := fields["total_amount"].(map[string]any), fields["po_number"].(map[string]any)
	if total["value"].(map[string]any)["amount"] != "72.00" || total["status"] != "found" || total["confidence"] != nil {
		t.Fatalf("total %v", total)
	}
	if v, present := po["value"]; !present || v != nil || po["status"] != "not_found" {
		t.Fatalf("po %v", po)
	}
	if total["origin"].(map[string]any)["kind"] != "amendment" || po["origin"] != nil {
		t.Fatalf("origin %v %v", total["origin"], po["origin"])
	}
	if p := inv["structure"].([]any); len(p) != 1 || len(other["structure"].([]any)) != 0 {
		t.Fatalf("structure %v %v", p, other["structure"])
	}
	items := inv["line_items"].([]any)
	if len(items) != 2 || items[0].(map[string]any)["description"] != "a" {
		t.Fatalf("items %v", items)
	}
	if f := inv["flags"].([]any); len(f) != 1 || f[0].(map[string]any)["code"] != "TOTAL_MISMATCH" {
		t.Fatalf("flags %v", f)
	}
	if len(other["fields"].(map[string]any)) != 0 || len(other["flags"].([]any)) != 0 {
		t.Fatalf("other %v", other)
	}

	_, stranger := e.tenant(t, 1000)
	if resp, _ = e.get(t, stranger, path); resp.StatusCode != http.StatusNotFound {
		t.Fatalf("cross-tenant result %d", resp.StatusCode)
	}
}

func TestDeleteDocument(t *testing.T) {
	e := newEnv(t)
	tenant, key := e.tenant(t, 1000)
	_, other := e.tenant(t, 1000)
	_, body := e.upload(t, key, "a.pdf", pdf("delete me"))
	id := body["document"].(map[string]any)["id"].(string)
	del := func(key, id string) int {
		req, _ := http.NewRequest(http.MethodDelete, e.srv.URL+"/v1/documents/"+id, nil)
		req.Header.Set("Authorization", "Bearer "+key)
		resp, _ := do(t, req)
		return resp.StatusCode
	}
	for name, got := range map[string]int{
		"another tenant": del(other, id) - 404,
		"a reviewer":     del(e.key(t, tenant, 1000, roleScopes["reviewer"]...), id) - 403,
		"a bad id":       del(key, "x") - 404,
	} {
		if got != 0 {
			t.Errorf("%s: off by %d", name, got)
		}
	}
	if got := del(key, id); got != 202 {
		t.Fatalf("delete: %d", got)
	}
	if got := del(key, id); got != 404 {
		t.Errorf("second delete: %d", got)
	}
	for _, path := range []string{"", "/ir", "/result"} {
		if resp, _ := e.get(t, key, "/v1/documents/"+id+path); resp.StatusCode != 404 {
			t.Errorf("%q still answers: %d", path, resp.StatusCode)
		}
	}
	if got := e.scalar(t, "SELECT string_agg(type || ' ' || status, ', ' ORDER BY type) FROM jobs"); got != "preflight cancelled, retention queued" {
		t.Errorf("jobs: %s", got)
	}
	if got := e.scalar(t, "SELECT actor_type FROM audit_log WHERE action = 'document.delete' AND target_id = $1", id); got != "api_key" {
		t.Errorf("audit: %q", got)
	}
	// The same file is a new document with a file of its own.
	resp, again := e.upload(t, key, "a.pdf", pdf("delete me"))
	if resp.StatusCode != 201 || again["document"].(map[string]any)["id"] == id {
		t.Errorf("upload after delete: %d %v", resp.StatusCode, again)
	}
	if n := len(e.blob.Objects); n != 2 {
		t.Errorf("%d files", n)
	}
}

func TestDuplicateUploadLeavesNoFile(t *testing.T) {
	e := newEnv(t)
	_, key := e.tenant(t, 1000)
	done := make(chan struct{})
	for range 8 { // the race is lost after the file is stored
		go func() { e.upload(t, key, "a.pdf", pdf("same")); done <- struct{}{} }()
	}
	for range 8 {
		<-done
	}
	if n := len(e.blob.Objects); n != 1 {
		t.Errorf("%d files for one document", n)
	}
}
