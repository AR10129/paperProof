package queue

import "testing"

func TestIdempotencyKey(t *testing.T) {
	a := IdempotencyKey(TypePreflight, "doc_1", "abc")
	if a != IdempotencyKey(TypePreflight, "doc_1", "abc") {
		t.Fatal("not deterministic")
	}
	if a == IdempotencyKey(TypePreflight, "doc_1abc") {
		t.Fatal("input boundaries must matter")
	}
	if a == IdempotencyKey(TypePreflight, "doc_2", "abc") {
		t.Fatal("different inputs collide")
	}
	if len(a) != 64 {
		t.Fatalf("len %d", len(a))
	}
}

// Must equal worker/tests/test_unit.py GO_PARITY_KEY: both sides derive keys
// for jobs the other enqueues.
func TestIdempotencyKeyMatchesWorker(t *testing.T) {
	if got := IdempotencyKey(TypePreflight, "doc_1", "abc"); got != "feddba572b02050b980995ef877085dd6d3abb3563308299cdaa4b8f559082d3" {
		t.Fatalf("got %s", got)
	}
}
