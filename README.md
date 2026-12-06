# paperProof

A self-hostable document-to-decision engine: messy business documents (PDFs, scans,
phone photos, DOCX) in; typed fields with evidence and calibrated confidence, risk
flags, cited answers and a human review loop out.

**Status: M1 (skeleton).** Upload → raw file stored → job queued → worker picks it up →
status visible, with health checks, one OpenTelemetry trace across api and worker, and
CI. Extraction arrives in later milestones; see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

No document data is used for training any model.

## Run it

Requirements: Docker (with Compose v2). For tests: Go 1.26, Python 3.12 with
[uv](https://docs.astral.sh/uv/), Node 22.

```bash
make up        # copies .env.example → .env on first run, builds, starts everything
make seed      # creates a tenant and prints an API key (shown once)
make smoke     # end-to-end check
```

Without `make` (e.g. Windows PowerShell):

```powershell
Copy-Item .env.example .env   # first time only
docker compose -f deploy/docker-compose.yml --env-file .env up -d --build --wait
docker compose -f deploy/docker-compose.yml --env-file .env run --rm ppctl create-tenant -name dev
```

| URL | What |
|---|---|
| http://localhost:8000 | Web UI (paste the API key) and API (`/v1/...`) |
| http://localhost:16686 | Jaeger: traces (one per document, spanning api and worker) |
| http://localhost:9090 | Prometheus |
| http://localhost:3000 | Grafana (admin / `GRAFANA_ADMIN_PASSWORD` from `.env`) |

## API (M1)

```bash
KEY=pp_xxxxxxxx_...
curl -H "Authorization: Bearer $KEY" -F file=@invoice.pdf http://localhost:8000/v1/documents
curl -H "Authorization: Bearer $KEY" http://localhost:8000/v1/documents
curl -H "Authorization: Bearer $KEY" http://localhost:8000/v1/documents/doc_...
```

Uploads are checked by content type (PDF, PNG, JPEG, TIFF, DOCX), size, page count and
image dimensions before anything is stored, and deduplicated per tenant by SHA-256.

## Develop

```bash
make test      # Go + Python tests; integration tests use the compose Postgres
make lint
make sqlc      # regenerate Go DB code after changing migrations/ or queries
```

## Layout

```
api/         Go API (stdlib net/http, pgx, sqlc) + ppctl operator CLI
worker/      Python worker (uv): queue runner and pipeline stages
web/         React + Vite UI
migrations/  SQL migrations (shared by both services)
deploy/      docker compose, Dockerfiles, Caddy/OTel/Prometheus/Grafana config
docs/        architecture, data model, stage contracts, eval plan, edge cases, ADRs
scripts/     smoke test
```
