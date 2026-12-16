package httpapi

import (
	"encoding/csv"
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"testing"
)

func (e *env) text(t *testing.T, key, path string) (*http.Response, string) {
	t.Helper()
	req, _ := http.NewRequest(http.MethodGet, e.srv.URL+path, nil)
	if key != "" {
		req.Header.Set("Authorization", "Bearer "+key)
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = resp.Body.Close() }()
	b, err := io.ReadAll(resp.Body)
	if err != nil {
		t.Fatal(err)
	}
	return resp, string(b)
}

func TestResultAsCSV(t *testing.T) {
	e := newEnv(t)
	tenant, key := e.tenant(t, 1000)
	doc, sub, _ := e.inReview(t, tenant, nil,
		testField{"total_amount", `{"amount":"-72.00","currency":"GBP"}`, "found", true},
		testField{"vendor_name", `"=HYPERLINK(\"http://x\",\"a\")"`, "found", false},
		testField{"po_number", "", "not_found", true})
	e.exec(t, `INSERT INTO line_items (sub_document_id, row_no, tenant_id, fields) VALUES
		($1, 1, $2, '{"description":"Bolts, \"M8\"\nlong","quantity":"3","amount":{"amount":"9.00","currency":null}}')`, sub, tenant)

	resp, body := e.text(t, key, "/v1/documents/"+doc+"/result?format=csv")
	if resp.StatusCode != http.StatusOK || !strings.HasPrefix(resp.Header.Get("Content-Type"), "text/csv") ||
		!strings.Contains(resp.Header.Get("Content-Disposition"), doc+".csv") {
		t.Fatalf("%d %v", resp.StatusCode, resp.Header)
	}
	rows, err := csv.NewReader(strings.NewReader(body)).ReadAll()
	if err != nil {
		t.Fatal(err)
	}
	got := map[string][]string{}
	for _, r := range rows[1:] {
		got[r[3]+r[4]] = r[5:8] // value, currency, status
	}
	for field, want := range map[string]string{
		"total_amount":           "-72.00|GBP|found", // a negative amount stays a number
		"vendor_name":            `'=HYPERLINK("http://x","a")||found, not reviewed`,
		"po_number":              "||not_found",
		"line_item.description1": "Bolts, \"M8\"\nlong||",
		"line_item.quantity1":    "3||",
		"line_item.amount1":      "9.00||",
	} {
		if s := strings.Join(got[field], "|"); s != want {
			t.Errorf("%s: %q, want %q", field, s, want)
		}
	}
	if len(got) != 6 {
		t.Errorf("rows %v", got)
	}
	_, stranger := e.tenant(t, 1000)
	if resp, _ := e.text(t, stranger, "/v1/documents/"+doc+"/result?format=csv"); resp.StatusCode != http.StatusNotFound {
		t.Fatalf("cross-tenant export %d", resp.StatusCode)
	}
}

func TestCSVValue(t *testing.T) {
	for raw, want := range map[string]string{
		`null`: "", `"a"`: "a", `1000000`: "1000000", `true`: "true", `["A","B"]`: "A; B",
		`{"amount":1000000,"currency":"EUR"}`: "1000000", `{"x":1}`: `{"x":1}`,
	} {
		if v, _ := csvValue(json.RawMessage(raw)); v != want {
			t.Errorf("%s: %q, want %q", raw, v, want)
		}
	}
}

func TestMetricsCountWaitingWork(t *testing.T) {
	e := newEnv(t)
	tenant, _ := e.tenant(t, 1000)
	e.inReview(t, tenant, nil)
	e.exec(t, `INSERT INTO jobs (id, tenant_id, type, idempotency_key, status, run_after) VALUES
		('j1', $1, 'parse', 'k1', 'queued', now() - interval '90 seconds'),
		('j2', $1, 'parse', 'k2', 'queued', now() + interval '1 hour'),
		('j3', $1, 'score', 'k3', 'running', now()),
		('j4', $1, 'score', 'k4', 'succeeded', now())`, tenant)
	_, body := e.text(t, "", "/metrics")
	for _, want := range []string{
		"pp_stats_up 1\n", `pp_jobs_queued{type="parse"} 2`, `pp_jobs_running{type="score"} 1`,
		`pp_oldest_job_seconds{type="parse"} 9`, "pp_documents_in_review 1\n", "pp_webhooks_waiting 0\n",
	} {
		if !strings.Contains(body, want) {
			t.Errorf("no %q in metrics", want)
		}
	}
	if strings.Contains(body, tenant) {
		t.Error("a tenant is named in the metrics")
	}

	e.exec(t, "DROP FUNCTION service_stats()") // the rest of the page must not go with it
	if resp, body := e.text(t, "", "/metrics"); resp.StatusCode != http.StatusOK || !strings.Contains(body, "pp_stats_up 0") ||
		!strings.Contains(body, "pp_http_requests_total") {
		t.Errorf("metrics without statistics: %d", resp.StatusCode)
	}
}
