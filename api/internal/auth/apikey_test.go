package auth

import (
	"strings"
	"testing"
)

func TestGenerateParseVerify(t *testing.T) {
	for range 200 { // secrets often contain "_" or "-"; exercise many
		full, prefix, hash, err := GenerateAPIKey()
		if err != nil {
			t.Fatal(err)
		}
		if !strings.HasPrefix(full, "pp_"+prefix+"_") {
			t.Fatalf("bad format %q", full)
		}
		got, err := ParseAPIKey(full)
		if err != nil || got != prefix {
			t.Fatalf("parse(%q) = %q, %v", full, got, err)
		}
		if !VerifyAPIKey(full, hash) {
			t.Fatal("verify failed for own key")
		}
		if VerifyAPIKey(full+"x", hash) {
			t.Fatal("verify accepted modified key")
		}
	}
}

func TestParseRejectsMalformed(t *testing.T) {
	for _, k := range []string{"", "pp", "pp_abc_def", "xx_abcdefgh_" + strings.Repeat("A", 43),
		"pp_abcdefgh_short", "pp_abcdefgh_" + strings.Repeat("!", 43)} {
		if _, err := ParseAPIKey(k); err == nil {
			t.Errorf("accepted %q", k)
		}
	}
}
