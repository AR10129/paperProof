package ids

import "testing"

func TestNewAndHasPrefix(t *testing.T) {
	id := New(Document)
	if !HasPrefix(id, Document) {
		t.Fatalf("%q should have prefix doc", id)
	}
	if HasPrefix(id, Job) {
		t.Fatalf("%q should not have prefix job", id)
	}
	for _, bad := range []string{"doc_", "doc_xyz", "doc01ARZ3NDEKTSV4RRFFQ69G5FAV", ""} {
		if HasPrefix(bad, Document) {
			t.Errorf("accepted %q", bad)
		}
	}
	if a, b := New(Job), New(Job); a == b {
		t.Fatal("ids collide")
	}
}
