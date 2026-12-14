package httpapi

import (
	"context"
	"strings"
	"testing"
	"time"
)

// searchable is a document as the worker leaves it when it can be asked about.
func (e *env) searchable(t *testing.T, tenant string) (doc, sub string) {
	t.Helper()
	doc, sub, _ = e.inReview(t, tenant, nil)
	e.exec(t, "UPDATE documents SET index_status = 'ready' WHERE id = $1", doc)
	return doc, sub
}

func shortWait(t *testing.T, d time.Duration) {
	old := questionWait
	questionWait = d
	t.Cleanup(func() { questionWait = old })
}

const citeSQL = `INSERT INTO citations (question_id, citation_no, tenant_id, document_id, sub_document_id, quote, highlight, section_path, places, score)
	VALUES ($1, 0, $2, $3, $4, 'The laws of Delaware apply.', 'Delaware', '{Article 9}', '[{"block_id":"b1","page":2,"bbox":[1,2,3,4]}]', 5)`

func TestAskWaitsForTheWorker(t *testing.T) {
	e := newEnv(t)
	tenant, key := e.tenant(t, 10000)
	doc, sub := e.searchable(t, tenant)
	e.inReview(t, tenant, nil) // not searchable

	go func() { // the worker
		ctx := context.Background()
		for range 200 {
			time.Sleep(20 * time.Millisecond)
			var id string
			if e.admin.QueryRow(ctx, "SELECT input->>'question_id' FROM jobs WHERE type = 'qa' AND priority = 10").Scan(&id) == nil {
				_, _ = e.admin.Exec(ctx, citeSQL, id, tenant, doc, sub)
				_, _ = e.admin.Exec(ctx, "UPDATE questions SET status = 'answered', answer = 'Delaware', finished_at = now() WHERE id = $1", id)
				return
			}
		}
	}()
	resp, out := e.send(t, key, "POST", "/v1/questions", object{"question": "  Which law\napplies? ", "doc_type": "invoice"})
	if resp.StatusCode != 200 || out["status"] != "answered" || out["answer"] != "Delaware" || out["question"] != "Which law applies?" ||
		out["unsearched_documents"].(float64) != 1 {
		t.Fatalf("%d %v", resp.StatusCode, out)
	}
	c := out["citations"].([]any)[0].(object)
	place := c["places"].([]any)[0].(object)
	if c["document_id"] != doc || c["highlight"] != "Delaware" || c["filename"] != "a.pdf" || place["page"].(float64) != 2 {
		t.Fatalf("citation %v", c)
	}

	// The document goes, and what was quoted from it goes with it.
	e.exec(t, "UPDATE documents SET deleted_at = now() WHERE id = $1", doc)
	_, out = e.get(t, key, "/v1/questions/"+out["id"].(string))
	if out["status"] != "not_found" || strings.Contains(out["answer"].(string), "Delaware") || len(out["citations"].([]any)) != 0 {
		t.Fatalf("after the deletion: %v", out)
	}
}

func TestAskAnswersLater(t *testing.T) {
	shortWait(t, 0)
	e := newEnv(t)
	tenant, key := e.tenant(t, 10000)
	doc, _ := e.searchable(t, tenant)
	resp, out := e.send(t, key, "POST", "/v1/questions", object{"question": "What is the total?", "document_ids": []string{doc, doc}})
	id, _ := out["id"].(string)
	if resp.StatusCode != 202 || out["status"] != "pending" || resp.Header.Get("Location") != "/v1/questions/"+id {
		t.Fatalf("%d %v", resp.StatusCode, out)
	}

	// Not supported by any passage: said in so many words.
	e.exec(t, "UPDATE questions SET status = 'not_found', finished_at = now() WHERE id = $1", id)
	if _, out = e.get(t, key, "/v1/questions/"+id); out["answer"] != notFoundMessage {
		t.Fatalf("%v", out)
	}

	// A question belongs to its tenant.
	_, other := e.tenant(t, 10000)
	if resp, _ := e.get(t, other, "/v1/questions/"+id); resp.StatusCode != 404 {
		t.Fatalf("other tenant: %d", resp.StatusCode)
	}
	if resp, _ := e.send(t, other, "POST", "/v1/questions", object{"question": "q", "document_ids": []string{doc}}); resp.StatusCode != 404 {
		t.Fatalf("other tenant's document: %d", resp.StatusCode)
	}
}

// Nobody may be left waiting because the worker gave up, or died.
func TestFailedSideJobs(t *testing.T) {
	shortWait(t, 0)
	e := newEnv(t)
	tenant, key := e.tenant(t, 10000)
	doc, _ := e.searchable(t, tenant)
	_, out := e.send(t, key, "POST", "/v1/questions", object{"question": "What is the total?"})
	e.exec(t, "UPDATE documents SET index_status = 'pending' WHERE id = $1", doc)
	e.exec(t, `INSERT INTO jobs (id, tenant_id, type, idempotency_key, input) VALUES ('job_i', $1, 'index', 'k', jsonb_build_object('document_id', $2::text))`, tenant, doc)
	e.exec(t, `UPDATE jobs SET status = 'running', attempts = max_attempts, locked_by = 'w', locked_at = now() - interval '1 day' WHERE tenant_id = $1`, tenant)
	if _, err := e.server.db.Pool.Exec(context.Background(), "SELECT reap_expired_jobs()"); err != nil {
		t.Fatal(err)
	}
	if _, out = e.get(t, key, "/v1/questions/"+out["id"].(string)); out["status"] != "failed" {
		t.Fatalf("%v", out)
	}
	if got := e.scalar(t, "SELECT index_status FROM documents WHERE id = $1", doc); got != "failed" {
		t.Fatalf("index %s", got)
	}
	if got := e.status(t, doc); got != "needs_review" {
		t.Fatalf("the document itself is %s", got)
	}
}

func TestAskIsChecked(t *testing.T) {
	shortWait(t, 0)
	e := newEnv(t)
	tenant, key := e.tenant(t, 10000)
	unread, _, _ := e.inReview(t, tenant, nil)
	for _, c := range []struct {
		name string
		body object
		want int
	}{
		{"empty", object{"question": " \n "}, 422},
		{"too long", object{"question": strings.Repeat("a", 501)}, 422},
		{"bad id", object{"question": "q", "document_ids": []string{"x"}}, 422},
		{"bad type", object{"question": "q", "doc_type": "poem"}, 422},
		{"bad date", object{"question": "q", "date_from": "1.1.2025"}, 422},
		{"unknown field", object{"question": "q", "tenant_id": "ten_x"}, 400},
		{"not searchable yet", object{"question": "q", "document_ids": []string{unread}}, 409},
		{"a NUL", object{"question": "a\x00b"}, 202},
	} {
		if resp, out := e.send(t, key, "POST", "/v1/questions", c.body); resp.StatusCode != c.want {
			t.Errorf("%s: %d %v", c.name, resp.StatusCode, out)
		}
	}
	for range maxPendingQuestions - 1 {
		e.send(t, key, "POST", "/v1/questions", object{"question": "q"})
	}
	if resp, _ := e.send(t, key, "POST", "/v1/questions", object{"question": "q"}); resp.StatusCode != 429 || resp.Header.Get("Retry-After") == "" {
		t.Errorf("flood: %d", resp.StatusCode)
	}
}
