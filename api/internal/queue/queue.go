// Package queue holds the api side of the Postgres job queue (ADR-0002):
// enqueueing only. Claiming and running jobs is the worker's job.
package queue

import (
	"crypto/sha256"
	"encoding/hex"
	"strings"
)

// Job types (keep in sync with worker/paperproof_worker/stages).
const (
	TypePreflight = "preflight"
	TypeQA        = "qa"
	TypeIndex     = "index"
)

// StageVersions are recorded on each job; bumping a stage version produces a
// new idempotency key so the stage re-runs.
var StageVersions = map[string]string{
	TypePreflight: "1",
	TypeQA:        "1",
	TypeIndex:     "1",
}

// IdempotencyKey is sha256(type, version, inputs...). Enqueueing the same work
// twice hits the unique constraint instead of creating a duplicate job.
func IdempotencyKey(jobType string, inputs ...string) string {
	h := sha256.New()
	h.Write([]byte(jobType + "\x00" + StageVersions[jobType] + "\x00" + strings.Join(inputs, "\x00")))
	return hex.EncodeToString(h.Sum(nil))
}
