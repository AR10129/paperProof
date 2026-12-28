package httpapi

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"sync"
	"testing"
	"time"

	"paperproof/api/internal/auth"
	"paperproof/api/internal/ids"
	"paperproof/api/internal/webhook"
)

type object = map[string]any

func (e *env) exec(t *testing.T, sql string, args ...any) {
	t.Helper()
	if _, err := e.admin.Exec(context.Background(), sql, args...); err != nil {
		t.Fatal(err)
	}
}

func (e *env) scalar(t *testing.T, sql string, args ...any) string {
	t.Helper()
	var s *string
	if err := e.admin.QueryRow(context.Background(), sql, args...).Scan(&s); err != nil {
		t.Fatalf("%s: %v", sql, err)
	}
	if s == nil {
		return "NULL"
	}
	return *s
}

func (e *env) send(t *testing.T, key, method, path string, body any) (*http.Response, object) {
	t.Helper()
	b, _ := json.Marshal(body)
	req, _ := http.NewRequest(method, e.srv.URL+path, bytes.NewReader(b))
	if key != "" {
		req.Header.Set("Authorization", "Bearer "+key)
	}
	return do(t, req)
}

type testField struct {
	name, value, status string
	accepted            bool
}

// inReview stores a document as the worker leaves it after scoring, and returns the ids.
func (e *env) inReview(t *testing.T, tenant string, signOff []string, fields ...testField) (doc, sub string, ext map[string]string) {
	t.Helper()
	doc, ext = ids.New(ids.Document), map[string]string{}
	sub = "sub_" + doc
	e.exec(t, `INSERT INTO documents (id, tenant_id, sha256, original_filename, mime, size_bytes, raw_key, status)
		VALUES ($1::text, $2, encode(sha256($1::text::bytea), 'hex'), 'a.pdf', 'application/pdf', 1, 'x', 'needs_review')`, doc, tenant)
	if signOff == nil {
		signOff = []string{}
	}
	e.exec(t, `INSERT INTO sub_documents (id, tenant_id, document_id, page_start, page_end, doc_type, doc_type_confidence, status,
		sign_off_reasons, versions) VALUES ($1, $2, $3, 1, 1, 'invoice', 1, 'needs_review', $4, '{"rules":"x"}')`, sub, tenant, doc, signOff)
	for _, f := range fields {
		id := ids.New(ids.Extraction)
		ext[f.name] = id
		var value, final any
		if f.value != "" {
			value = f.value
		}
		route, source, reasons := "needs_review", any(nil), []string{"LOW_CONFIDENCE"}
		if f.accepted {
			route, source, final, reasons = "auto_accepted", "pipeline", value, []string{}
		}
		e.exec(t, `INSERT INTO extractions (id, tenant_id, sub_document_id, field, value, raw_value, status, confidence, route,
			review_reasons, final_value, final_source) VALUES ($1, $2, $3, $4, $5::jsonb, $5::jsonb, $6, 0.6, $7, $8, $9::jsonb, $10)`,
			id, tenant, sub, f.name, value, f.status, route, reasons, final, source)
	}
	return doc, sub, ext
}

func (e *env) status(t *testing.T, doc string) string {
	return e.scalar(t, "SELECT status FROM documents WHERE id = $1", doc)
}

func TestReviewFinishesADocument(t *testing.T) {
	e := newEnv(t)
	tenant, key := e.tenant(t, 10000)
	e.exec(t, `INSERT INTO webhook_endpoints (id, tenant_id, url, secret_enc) VALUES ('whe_1', $1, 'https://example.com', '')`, tenant)
	doc, sub, ext := e.inReview(t, tenant, nil,
		testField{"total_amount", `{"amount":"72.00","currency":"GBP"}`, "found", false},
		testField{"invoice_number", `"INV-1"`, "found", false},
		testField{"po_number", `"PO-9"`, "found", false},
		testField{"due_date", "", "not_found", false},
		testField{"vendor_name", `"Acme"`, "found", true})

	_, q := e.get(t, key, "/v1/review/queue")
	if item := q["items"].([]any)[0].(object); q["total"].(float64) != 1 || item["open_fields"].(float64) != 4 || item["document_id"] != doc {
		t.Fatalf("queue %v", q)
	}

	review := func(field string, body object) object {
		t.Helper()
		resp, out := e.send(t, key, "POST", "/v1/extractions/"+ext[field]+"/review", body)
		if resp.StatusCode != 200 {
			t.Fatalf("%s: %d %v", field, resp.StatusCode, out)
		}
		return out
	}
	review("invoice_number", object{"action": "accept", "version": 1})
	out := review("total_amount", object{"action": "edit", "version": 1, "value": object{"amount": "77.00", "currency": "GBP"}})
	f := out["field"].(object)
	r := f["review"].(object)
	if f["value"].(object)["amount"] != "77.00" || r["state"] != "corrected" || r["original"].(object)["amount"] != "72.00" ||
		r["by_name"] != "k" || f["version"].(float64) != 2 || f["settled"] != true {
		t.Fatalf("corrected field %v", f)
	}
	if f := review("po_number", object{"action": "not_present", "version": 1})["field"].(object); f["value"] != nil || f["status"] != "not_found" {
		t.Fatalf("not present %v", f)
	}
	if e.status(t, doc) != "needs_review" {
		t.Fatal("finished with an open field")
	}
	if out := review("due_date", object{"action": "accept", "version": 1}); out["finished"] != true {
		t.Fatalf("last review %v", out)
	}

	if got := e.status(t, doc); got != "finalized" {
		t.Fatalf("status %s", got)
	}
	if n := e.scalar(t, "SELECT count(*)::text FROM reviews WHERE tenant_id = $1", tenant); n != "4" {
		t.Errorf("reviews %s", n)
	}
	if n := e.scalar(t, "SELECT string_agg(action, ',' ORDER BY id) FROM audit_log WHERE tenant_id = $1", tenant); n !=
		"review.accept,review.edit,review.not_present,review.accept,document.finalized" {
		t.Errorf("audit %s", n)
	}
	// The corrected document becomes an eval case with what a person decided, and only that.
	var truth, meta object
	_ = json.Unmarshal([]byte(e.scalar(t, "SELECT ground_truth::text FROM eval_cases WHERE doc_ref = $1 AND source = 'human_correction'", sub)), &truth)
	_ = json.Unmarshal([]byte(e.scalar(t, "SELECT meta::text FROM eval_cases WHERE doc_ref = $1", sub)), &meta)
	want := object{"fields": object{"total_amount": object{"amount": "77.00", "currency": "GBP"}, "invoice_number": "INV-1",
		"po_number": nil, "due_date": nil}}
	if !reflect.DeepEqual(truth, want) || !reflect.DeepEqual(meta["corrected"], []any{"po_number", "total_amount"}) {
		t.Errorf("eval case %v %v", truth, meta)
	}
	if got := e.scalar(t, "SELECT status || ':' || (payload->>'document_id') FROM webhook_deliveries WHERE endpoint_id = 'whe_1'"); got != "pending:"+doc {
		t.Errorf("delivery %s", got)
	}

	// The result keeps what the pipeline said next to what the person said; nothing can be changed any more.
	_, res := e.get(t, key, "/v1/documents/"+doc+"/result")
	if d := res["documents"].([]any)[0].(object); res["status"] != "finalized" || d["fields"].(object)["vendor_name"].(object)["review"] != nil {
		t.Errorf("result %v", res)
	}
	if resp, out := e.send(t, key, "POST", "/v1/extractions/"+ext["po_number"]+"/review", object{"action": "accept", "version": 2}); resp.StatusCode != 409 ||
		out["error"].(object)["code"] != "not_in_review" {
		t.Errorf("review after the end: %d %v", resp.StatusCode, out)
	}
}

// Two people decide the same field: the first decision counts.
func TestSecondReviewerGets409AndTheStoredValue(t *testing.T) {
	e := newEnv(t)
	tenant, key := e.tenant(t, 10000)
	_, _, ext := e.inReview(t, tenant, nil, testField{"invoice_number", `"INV-1"`, "found", false},
		testField{"po_number", `"P"`, "found", false})
	path := "/v1/extractions/" + ext["invoice_number"] + "/review"
	if resp, out := e.send(t, key, "POST", path, object{"action": "edit", "value": "INV-7", "version": 1}); resp.StatusCode != 200 {
		t.Fatalf("%d %v", resp.StatusCode, out)
	}
	resp, out := e.send(t, key, "POST", path, object{"action": "accept", "version": 1})
	if resp.StatusCode != 409 || out["error"].(object)["code"] != "version_conflict" || out["current"].(object)["value"] != "INV-7" {
		t.Fatalf("%d %v", resp.StatusCode, out)
	}
	// With the new version the second reviewer may still change it.
	if resp, out = e.send(t, key, "POST", path, object{"action": "accept", "version": 2}); resp.StatusCode != 200 ||
		out["field"].(object)["value"] != "INV-1" {
		t.Fatalf("%d %v", resp.StatusCode, out)
	}
}

func TestAFinishedPartStaysFinal(t *testing.T) {
	e := newEnv(t)
	tenant, key := e.tenant(t, 10000)
	doc, _, ext := e.inReview(t, tenant, nil, testField{"po_number", `"B"`, "found", false})
	e.exec(t, `INSERT INTO sub_documents (id, tenant_id, document_id, page_start, page_end, doc_type, doc_type_confidence, status,
		sign_off_reasons, versions) VALUES ('sub_open', $1, $2, 2, 2, 'other', 0, 'needs_review', '{DOC_TYPE_UNCERTAIN}', '{}')`, tenant, doc)
	path := "/v1/extractions/" + ext["po_number"] + "/review"
	if resp, out := e.send(t, key, "POST", path, object{"action": "accept", "version": 1}); resp.StatusCode != 200 || out["finished"] != false {
		t.Fatalf("%d %v", resp.StatusCode, out)
	}
	if resp, out := e.send(t, key, "POST", path, object{"action": "not_present", "version": 2}); resp.StatusCode != 409 ||
		out["error"].(object)["code"] != "not_in_review" {
		t.Fatalf("%d %v", resp.StatusCode, out)
	}
}

func TestTwoReviewersFinishTogether(t *testing.T) {
	e := newEnv(t)
	tenant, key := e.tenant(t, 100000)
	for range 5 {
		doc, _, ext := e.inReview(t, tenant, nil, testField{"invoice_number", `"A"`, "found", false}, testField{"po_number", `"B"`, "found", false})
		var wg sync.WaitGroup
		for _, id := range ext {
			wg.Go(func() {
				e.send(t, key, "POST", "/v1/extractions/"+id+"/review", object{"action": "accept", "version": 1})
			})
		}
		wg.Wait()
		if got := e.status(t, doc); got != "finalized" {
			t.Fatalf("status %s: both reviewers saw the other's field open", got)
		}
	}
}

func TestSignOff(t *testing.T) {
	e := newEnv(t)
	tenant, key := e.tenant(t, 10000)
	doc, sub, ext := e.inReview(t, tenant, []string{"DOC_TYPE_UNCERTAIN"}, testField{"po_number", `"B"`, "found", false})
	sign := func(version int) (int, object) {
		resp, out := e.send(t, key, "POST", "/v1/sub-documents/"+sub+"/sign-off", object{"version": version})
		return resp.StatusCode, out
	}
	if code, out := sign(1); code != 409 || out["error"].(object)["code"] != "fields_open" {
		t.Fatalf("%d %v", code, out)
	}
	e.send(t, key, "POST", "/v1/extractions/"+ext["po_number"]+"/review", object{"action": "accept", "version": 1})
	if e.status(t, doc) != "needs_review" {
		t.Fatal("finished without the sign-off")
	}
	if code, out := sign(7); code != 409 || out["error"].(object)["code"] != "version_conflict" {
		t.Fatalf("%d %v", code, out)
	}
	if code, out := sign(1); code != 200 || out["finished"] != true || e.status(t, doc) != "finalized" {
		t.Fatalf("%d %v", code, out)
	}
	if n := e.scalar(t, "SELECT count(*)::text FROM eval_cases WHERE tenant_id = $1", tenant); n != "0" {
		t.Errorf("a document nobody corrected became an eval case")
	}
}

func TestReviewValuesAreChecked(t *testing.T) {
	e := newEnv(t)
	tenant, key := e.tenant(t, 10000)
	_, _, ext := e.inReview(t, tenant, nil,
		testField{"total_amount", "", "ambiguous", false}, testField{"due_date", `"2026-05-13"`, "found", false})
	for _, c := range []struct {
		field string
		body  object
		code  int
		err   string
	}{
		{"total_amount", object{"action": "accept", "version": 1}, 422, "nothing_to_accept"},
		{"total_amount", object{"action": "edit", "value": "72", "version": 1}, 422, "bad_value"},
		{"total_amount", object{"action": "edit", "value": object{"amount": "1,200", "currency": "USD"}, "version": 1}, 422, "bad_value"},
		{"due_date", object{"action": "edit", "value": "2026-02-30", "version": 1}, 422, "bad_value"},
		{"due_date", object{"action": "edit", "version": 1}, 422, "bad_value"},
		{"due_date", object{"action": "delete", "version": 1}, 400, "bad_request"},
		{"due_date", object{"action": "accept", "version": 1, "other": 1}, 400, "bad_request"},
	} {
		resp, out := e.send(t, key, "POST", "/v1/extractions/"+ext[c.field]+"/review", c.body)
		if resp.StatusCode != c.code || out["error"].(object)["code"] != c.err {
			t.Errorf("%v: %d %v", c.body, resp.StatusCode, out)
		}
	}
	// Typing what was already there is not a correction.
	_, out := e.send(t, key, "POST", "/v1/extractions/"+ext["due_date"]+"/review", object{"action": "edit", "value": " 2026-05-13 ", "version": 1})
	if s := out["field"].(object)["review"].(object)["state"]; s != "accepted" {
		t.Errorf("state %v", s)
	}
}

func TestNormalizeValue(t *testing.T) {
	for _, c := range []struct{ field, in, want string }{
		{"parties", `["  A  Inc. ", "B"]`, `["A Inc.","B"]`},
		{"parties", `[]`, ""},
		{"parties", `[" "]`, ""},
		{"renewal_notice_days", `30`, `30`},
		{"renewal_notice_days", `"30"`, ""},
		{"renewal_notice_days", `-1`, ""},
		{"amount_due", `{"amount":"-3.5","currency":null}`, `{"amount":"-3.5","currency":null}`},
		{"amount_due", `{"amount":"3.5","currency":"usd"}`, ""},
		{"amount_due", `{"amount":3.5}`, ""},
		{"currency", `"EUR"`, `"EUR"`},
		{"currency", `"$"`, ""},
		{"governing_law", "\"New\\n York\"", `"New York"`},
		{"governing_law", `null`, ""},
	} {
		got, err := normalizeValue(c.field, json.RawMessage(c.in))
		if string(got) != c.want || (err == nil) != (c.want != "") {
			t.Errorf("%s %s: got %s %v", c.field, c.in, got, err)
		}
	}
}

func TestOtherTenantsAndScopes(t *testing.T) {
	e := newEnv(t)
	tenant, _ := e.tenant(t, 10000)
	doc, sub, ext := e.inReview(t, tenant, []string{"X"}, testField{"po_number", `"B"`, "found", false})
	e.exec(t, `INSERT INTO pages (document_id, page_no, tenant_id, width, height, page_kind, image_key) VALUES ($1, 1, $2, 1, 1, 'scanned', 'img')`, doc, tenant)
	e.blob.Objects["img"] = []byte("png")

	_, stranger := e.tenant(t, 10000)
	for _, c := range [][2]string{{"POST", "/v1/extractions/" + ext["po_number"] + "/review"}, {"POST", "/v1/sub-documents/" + sub + "/sign-off"},
		{"GET", "/v1/documents/" + doc + "/pages/1.png"}} {
		body := object{"version": 1}
		if strings.Contains(c[1], "extractions") {
			body["action"] = "accept"
		}
		if resp, _ := e.send(t, stranger, c[0], c[1], body); resp.StatusCode != 404 {
			t.Errorf("%s: %d", c[1], resp.StatusCode)
		}
	}
	if _, q := e.get(t, stranger, "/v1/review/queue"); q["total"].(float64) != 0 {
		t.Errorf("queue of a stranger %v", q)
	}

	reader := e.key(t, tenant, 10000, scopeRead)
	for path, want := range map[string]int{"/v1/review/queue": 200, "/v1/documents/" + doc + "/pages/1.png": 200,
		"/v1/documents/" + doc + "/pages/2.png": 404, "/v1/documents/" + doc + "/pages/x": 404, "/v1/settings": 403, "/v1/webhooks": 403} {
		if resp, _ := e.get(t, reader, path); resp.StatusCode != want {
			t.Errorf("%s: %d, want %d", path, resp.StatusCode, want)
		}
	}
	if resp, _ := e.send(t, reader, "POST", "/v1/extractions/"+ext["po_number"]+"/review", object{"action": "accept", "version": 1}); resp.StatusCode != 403 {
		t.Errorf("a reader reviewed: %d", resp.StatusCode)
	}
	if resp, _ := e.upload(t, reader, "a.pdf", pdf("x")); resp.StatusCode != 403 {
		t.Errorf("a reader uploaded: %d", resp.StatusCode)
	}
}

// ---------------------------------------------------------------- sessions

func TestSession(t *testing.T) {
	e := newEnv(t)
	tenant, _ := e.tenant(t, 1000)
	hash, _ := auth.HashPassword("pw-1")
	user := ids.New(ids.User)
	e.exec(t, "INSERT INTO users (id, tenant_id, email, password_hash, role) VALUES ($1, $2, 'Ann@example.com', $3, 'reviewer')", user, tenant, hash)

	login := func(email, password string, header ...string) (*http.Response, object) {
		b, _ := json.Marshal(object{"email": email, "password": password})
		req, _ := http.NewRequest("POST", e.srv.URL+"/v1/session", bytes.NewReader(b))
		for i := 0; i+1 < len(header); i += 2 {
			req.Header.Set(header[i], header[i+1])
		}
		return do(t, req)
	}
	for _, c := range [][2]string{{"ann@example.com", "wrong"}, {"nobody@example.com", "pw-1"}, {"", ""}} {
		if resp, out := login(c[0], c[1]); resp.StatusCode != 401 || out["error"].(object)["code"] != "bad_login" {
			t.Errorf("%v: %d %v", c, resp.StatusCode, out)
		}
	}
	if resp, _ := login("ann@example.com", "pw-1", "Sec-Fetch-Site", "cross-site"); resp.StatusCode != 403 {
		t.Errorf("login from another site: %d", resp.StatusCode)
	}
	resp, me := login("ANN@example.com ", "pw-1")
	if resp.StatusCode != 200 || me["id"] != user || me["role"] != "reviewer" {
		t.Fatalf("%d %v", resp.StatusCode, me)
	}
	c := resp.Cookies()[0]
	if !c.HttpOnly || !c.Secure || c.SameSite != http.SameSiteStrictMode {
		t.Errorf("cookie %+v", c)
	}
	with := func(method, path, site string) int {
		req, _ := http.NewRequest(method, e.srv.URL+path, strings.NewReader(`{"version":1}`))
		req.AddCookie(&http.Cookie{Name: c.Name, Value: c.Value})
		if site != "" {
			req.Header.Set("Sec-Fetch-Site", site)
		}
		resp, _ := do(t, req)
		return resp.StatusCode
	}
	if got := with("GET", "/v1/review/queue", "same-origin"); got != 200 {
		t.Errorf("queue with a session: %d", got)
	}
	if got := with("GET", "/v1/settings", ""); got != 403 {
		t.Errorf("a reviewer read the settings: %d", got)
	}
	if got := with("POST", "/v1/sub-documents/x/sign-off", "cross-site"); got != 403 {
		t.Errorf("another site acted for the user: %d", got)
	}
	if got := with("POST", "/v1/sub-documents/x/sign-off", "same-origin"); got != 404 {
		t.Errorf("same site: %d", got)
	}
	if strings.Contains(e.scalar(t, "SELECT encode(token_hash, 'escape') FROM sessions"), c.Value) {
		t.Error("the token itself is stored")
	}
	if got := with("DELETE", "/v1/session", "same-origin"); got != 204 {
		t.Errorf("logout %d", got)
	}
	if got := with("GET", "/v1/session", ""); got != 401 {
		t.Errorf("the session still works after logout: %d", got)
	}

	e.exec(t, "UPDATE users SET disabled_at = now()")
	if resp, _ := login("ann@example.com", "pw-1"); resp.StatusCode != 401 {
		t.Errorf("a disabled user signed in: %d", resp.StatusCode)
	}
}

func TestLoginIsRateLimited(t *testing.T) {
	e := newEnv(t)
	for i := range 20 {
		resp, _ := e.send(t, "", "POST", "/v1/session", object{"email": "a@example.com", "password": "x"})
		if resp.StatusCode == 429 {
			return
		}
		if resp.StatusCode != 401 {
			t.Fatalf("attempt %d: %d", i, resp.StatusCode)
		}
	}
	t.Fatal("20 attempts without a limit")
}

// ---------------------------------------------------------------- settings and webhooks

func TestSettings(t *testing.T) {
	e := newEnv(t)
	_, key := e.tenant(t, 1000)
	_, s := e.get(t, key, "/v1/settings")
	if s["review_threshold"] != nil || s["version"].(float64) != 1 {
		t.Fatalf("%v", s)
	}
	put := func(body object) (int, object) {
		resp, out := e.send(t, key, "PUT", "/v1/settings", body)
		return resp.StatusCode, out
	}
	if code, out := put(object{"review_threshold": 0.95, "max_cost_usd_per_doc": 0.25, "version": 1}); code != 200 ||
		out["review_threshold"].(float64) != 0.95 || out["max_cost_usd_per_doc"].(float64) != 0.25 {
		t.Fatalf("%d %v", code, out)
	}
	if s["retention_days"].(float64) != 30 || s["redaction_enabled"] != false || s["llm_backend"] != "hosted" {
		t.Errorf("privacy defaults: %v", s)
	}
	if code, out := put(object{"max_cost_usd_per_doc": 0.25, "version": 2, "retention_days": 7, "redaction_enabled": true, "llm_backend": "selfhost"}); code != 200 ||
		out["retention_days"].(float64) != 7 || out["redaction_enabled"] != true || out["llm_backend"] != "selfhost" {
		t.Errorf("%d %v", code, out)
	}
	// A client that does not know the privacy settings does not reset them.
	if _, out := put(object{"max_cost_usd_per_doc": 0.5, "version": 3}); out["redaction_enabled"] != true || out["llm_backend"] != "selfhost" || out["retention_days"].(float64) != 7 {
		t.Errorf("privacy settings were lost: %v", out)
	}
	for _, bad := range []object{{"retention_days": 0}, {"retention_days": 3651}, {"llm_backend": "elsewhere"}} {
		bad["max_cost_usd_per_doc"], bad["version"] = 0.25, 4
		if code, _ := put(bad); code != 422 {
			t.Errorf("%v: %d", bad, code)
		}
	}
	if code, _ := put(object{"review_threshold": nil, "max_cost_usd_per_doc": 0.25, "version": 1}); code != 409 {
		t.Errorf("old version: %d", code)
	}
	if code, _ := put(object{"review_threshold": 1.5, "max_cost_usd_per_doc": 0.25, "version": 2}); code != 422 {
		t.Errorf("threshold 1.5: %d", code)
	}
	if code, out := put(object{"review_threshold": nil, "max_cost_usd_per_doc": 0.25, "version": 4}); code != 200 || out["review_threshold"] != nil {
		t.Errorf("back to the default: %d %v", code, out)
	}
}

// The endpoint is down, comes back, and gives up after 24 hours.
func TestWebhookDelivery(t *testing.T) {
	e := newEnv(t)
	sealer, _ := webhook.NewSealer(strings.Repeat("k", 32))
	e.server.sealer, e.server.webhookPrivate = sealer, true
	tenant, key := e.tenant(t, 1000)

	var mu sync.Mutex
	answer := 503
	var got []*http.Request
	var bodies [][]byte
	hook := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		defer mu.Unlock()
		b, _ := io.ReadAll(r.Body)
		got, bodies = append(got, r), append(bodies, b)
		w.WriteHeader(answer)
	}))
	defer hook.Close()

	resp, created := e.send(t, key, "POST", "/v1/webhooks", object{"url": hook.URL})
	if resp.StatusCode != 201 {
		t.Fatalf("%d %v", resp.StatusCode, created)
	}
	secret := created["secret"].(string)
	if _, list := e.get(t, key, "/v1/webhooks"); strings.Contains(fmt.Sprint(list), secret) {
		t.Error("the secret is shown again")
	}
	if strings.Contains(e.scalar(t, "SELECT encode(secret_enc, 'escape') FROM webhook_endpoints"), secret[6:]) {
		t.Error("the secret is stored in plain text")
	}

	doc, _, ext := e.inReview(t, tenant, nil, testField{"po_number", `"B"`, "found", false})
	e.send(t, key, "POST", "/v1/extractions/"+ext["po_number"]+"/review", object{"action": "accept", "version": 1})

	d := webhook.NewDispatcher(e.server.db, sealer, slog.New(slog.NewTextHandler(io.Discard, nil)), nil, true)
	once := func(want int) {
		t.Helper()
		if n, err := d.Once(context.Background()); err != nil || n != want {
			t.Fatalf("sent %d (%v), want %d", n, err, want)
		}
	}
	deliveries := func() object {
		_, out := e.get(t, key, "/v1/webhooks/"+created["id"].(string)+"/deliveries")
		return out["deliveries"].([]any)[0].(object)
	}
	once(1)
	once(0) // not due yet
	if x := deliveries(); x["status"] != "pending" || x["last_status"].(float64) != 503 || x["attempts"].(float64) != 1 {
		t.Fatalf("after a failure %v", x)
	}
	mu.Lock()
	answer = 200
	mu.Unlock()
	e.exec(t, "UPDATE webhook_deliveries SET next_attempt_at = now()")
	once(1)
	if x := deliveries(); x["status"] != "delivered" || x["attempts"].(float64) != 2 || x["delivered_at"] == nil {
		t.Fatalf("after success %v", x)
	}
	// The receiver can check who sent it, and tell a repeat by the id.
	r, body := got[1], bodies[1]
	var at int64
	var sum string
	if _, err := fmt.Sscanf(strings.Replace(r.Header.Get(webhook.SignatureHeader), ",v1=", " ", 1), "t=%d %s", &at, &sum); err != nil {
		t.Fatal(err)
	}
	if webhook.Sign(secret, time.Unix(at, 0), body) != r.Header.Get(webhook.SignatureHeader) {
		t.Error("signature does not verify")
	}
	if !bytes.Contains(body, []byte(doc)) || got[0].Header.Get(webhook.DeliveryHeader) != r.Header.Get(webhook.DeliveryHeader) {
		t.Errorf("body %s", body)
	}

	mu.Lock()
	answer = 500
	mu.Unlock()
	e.exec(t, `UPDATE webhook_deliveries SET status = 'pending', next_attempt_at = now(), created_at = now() - interval '25 hours'`)
	once(1)
	if x := deliveries(); x["status"] != "dead" || x["next_attempt_at"] != nil {
		t.Errorf("after a day %v", x)
	}
	e.exec(t, "UPDATE webhook_deliveries SET next_attempt_at = now()")
	once(0)

	if resp, _ := e.send(t, key, "DELETE", "/v1/webhooks/"+created["id"].(string), nil); resp.StatusCode != 204 {
		t.Errorf("delete %d", resp.StatusCode)
	}
}

func TestWebhooksNeedAKey(t *testing.T) {
	e := newEnv(t)
	_, key := e.tenant(t, 1000)
	if resp, _ := e.send(t, key, "POST", "/v1/webhooks", object{"url": "https://example.com"}); resp.StatusCode != 503 {
		t.Errorf("without PP_SECRET_KEY: %d", resp.StatusCode)
	}
	e.server.sealer, _ = webhook.NewSealer(strings.Repeat("k", 32))
	if resp, _ := e.send(t, key, "POST", "/v1/webhooks", object{"url": "http://postgres:5432"}); resp.StatusCode != 422 {
		t.Errorf("internal address: %d", resp.StatusCode)
	}
}
