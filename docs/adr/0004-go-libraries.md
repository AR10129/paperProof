# ADR-0004: Go libraries (grouped)

- Status: proposed · Date: 2026-12-06

| Concern | Options | Failure modes | Decision |
|---|---|---|---|
| HTTP routing | **stdlib `net/http` (1.22+ patterns)**; chi; echo | stdlib: less middleware ecosystem. chi/echo: extra dep, little gain now that stdlib has method+path patterns | stdlib; small in-house middleware (auth, request id, recover, otel, rate limit) |
| DB driver | **pgx v5**; database/sql + lib/pq | lib/pq in maintenance mode, no COPY/LISTEN niceties | pgx (pool, LISTEN/NOTIFY) |
| Query layer | **sqlc**; GORM; hand-written | GORM hides SQL, poor fit for SKIP LOCKED/RLS; hand-written is error-prone | sqlc (compile-time checked SQL) |
| Migrations | **golang-migrate**; goose; atlas | migrate: dirty-state on failed migration needs manual fix | golang-migrate, plain SQL files in `/migrations` shared by both languages |
| MIME sniffing | **gabriel-vasile/mimetype**; `http.DetectContentType`; libmagic (cgo) | stdlib can't tell DOCX from ZIP; libmagic needs cgo | mimetype; plus explicit OOXML check for DOCX |
| JSON Schema | **santhosh-tekuri/jsonschema v6**; xeipuuv/gojsonschema | gojsonschema unmaintained, old drafts | santhosh-tekuri (draft 2020-12) |
| Rate limiting | **golang.org/x/time/rate** per key (in-memory); Redis | in-memory is per-replica | x/time/rate; revisit with >1 api replica |
| Observability | **OpenTelemetry Go SDK**, prometheus client_golang | — | as listed |
| Password hashing | **golang.org/x/crypto/argon2** | — | argon2id |

## Mitigations
Each dependency pinned in `go.mod`; `govulncheck` in CI.

## How we'll know it was wrong
Repeated boilerplate in routing middleware that a router would remove, or sqlc unable to express a required query (then hand-write that query only).
