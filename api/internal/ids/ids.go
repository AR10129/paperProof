// Package ids generates prefixed ULIDs (ADR-0012), e.g. "doc_01JF...".
package ids

import (
	"crypto/rand"
	"strings"
	"time"

	"github.com/oklog/ulid/v2"
)

const (
	Tenant   = "ten"
	Document = "doc"
	Job      = "job"
	APIKey   = "key"
	User     = "usr"

	Extraction = "ext"
	Review     = "rev"
	Webhook    = "whe"
	Question   = "qst"
)

// New returns prefix + "_" + a new ULID. ULIDs sort by creation time.
func New(prefix string) string {
	return prefix + "_" + ulid.MustNew(ulid.Timestamp(time.Now()), rand.Reader).String()
}

// HasPrefix reports whether id is a well-formed ID of the given type.
func HasPrefix(id, prefix string) bool {
	rest, ok := strings.CutPrefix(id, prefix+"_")
	if !ok {
		return false
	}
	_, err := ulid.ParseStrict(rest)
	return err == nil
}
