# paperProof

A self-hostable document-to-decision engine: messy business documents (PDFs, scans,
phone photos, DOCX) in; typed fields with evidence and calibrated confidence, risk
flags, cited answers and a human review loop out.

**Status: M9 (privacy and security).** Upload → preflight (encryption/repair checks, DOCX
and image conversion, per-page kind, orientation, deskew, phone-photo perspective) →
parse into a layout-aware Document IR v1 (blocks with boxes, OCR confidence, tables
merged across pages, running headers/footers, section numbers, language) → classify and split
→ extract fields, line items and contract clauses, each with the text it came from → validate
(arithmetic, dates, evidence) and flag what does not add up or is a risk. In a contract, later
amendments override the agreement, and every value says which part and section it is from → score
every field with a calibrated confidence → accept it or send it to a person, who sees the page with
the source marked and accepts, edits or rejects the value with one key. A finished document is
announced by a signed webhook. Questions about one document or all of them are answered with a quote
and its place on the page, never with generated text.

Extraction is done by rules and small linear models, without an LLM. On `test`, F1 is 88.0 for
invoices, 74.4 for receipts and 80.1 for contract fields; for contract clauses, the right sentence is
found with 69.6 F1. **No field is accepted without a person yet**: the bar is that at least 98% of accepted
fields are right with 95% confidence, and invoices (97.6%), contracts (95.3%) and receipts (91.2%) are below
it. **Answers to questions need a look at the quote**: on `test`,
86.3% of the given answers were right and 92.3% of the unanswerable questions were refused.
See the reports for [privacy and security](evals/reports/m9-privacy-security/README.md),
[questions](evals/reports/m8-questions/README.md), [confidence](evals/reports/m7-confidence-review/README.md),
[contracts](evals/reports/m6-contracts/README.md) and
[invoices and receipts](evals/reports/m5-invoices-receipts/README.md).

## Privacy

**No document data is used for training.** With the default settings nothing leaves your machines: no language
model is called at all. Per tenant, in the web UI under Settings (or `PUT /v1/settings`):

- **Retention.** Documents are deleted after a number of days (30 by default), or at once with
  `DELETE /v1/documents/{id}`: the files, all text read from them and the answers that quote them. What stays is that
  there was a document, and who did what to it.
- **Hide personal data** from language models: names, e-mail addresses, phone, account and card numbers become
  placeholders before a text is sent. It finds about 95% of them, names less often than numbers, and makes the
  answers somewhat worse.
- **Only on our own machines.** Documents go to a model you host (Ollama, vLLM) or fail. They never fall back to the
  hosted one.

If you configure a hosted model, its provider's terms apply to what you send. Free tiers often allow training on it.

Files are read in a process without passwords, internet or network. Encryption on disk is up to the disk: use an
encrypted volume. Put a server with TLS in front before you open it to a network.

To publish a document, for example in a demo, make a copy with black boxes burned into pictures of the pages:

```bash
docker run --rm -v "$PWD:/work" --user "$(id -u)" --entrypoint python paperproof-worker:dev \
  -m paperproof_worker.tools.redact_pdf /work/in.pdf /work/out.pdf --hide "12 Elm Street"
```

It hides names, e-mail addresses, phone, account and card numbers. Name street addresses with `--hide`; it does not see
them, nor signatures and faces. Look at every page before publishing.

## Run it

Requirements: Docker (with Compose v2). For tests: Go 1.26, Python 3.12 with
[uv](https://docs.astral.sh/uv/), Node 22.

```bash
make up        # copies .env.example → .env on first run, builds, starts everything
make seed      # creates a tenant and prints its id and an API key (shown once)
make user TENANT=ten_... EMAIL=you@example.com ROLE=admin   # a login for the web UI; prints the password once
make smoke     # end-to-end check
```

Without `make` (e.g. Windows PowerShell):

```powershell
Copy-Item .env.example .env   # first time only
docker compose -f deploy/docker-compose.yml --env-file .env up -d --build --wait
docker compose -f deploy/docker-compose.yml --env-file .env run --rm ppctl create-tenant -name dev
docker compose -f deploy/docker-compose.yml --env-file .env run --rm ppctl create-user -tenant ten_... -email you@example.com -role admin
```

| URL | What |
|---|---|
| http://localhost:8000 | Web UI (sign in) and API (`/v1/...`) |
| http://localhost:16686 | Jaeger: traces (one per document, spanning api and worker) |
| http://localhost:9090 | Prometheus |
| http://localhost:3000 | Grafana (admin / `GRAFANA_ADMIN_PASSWORD` from `.env`) |

## API

```bash
KEY=pp_xxxxxxxx_...
curl -H "Authorization: Bearer $KEY" -F file=@invoice.pdf http://localhost:8000/v1/documents
curl -H "Authorization: Bearer $KEY" http://localhost:8000/v1/documents
curl -H "Authorization: Bearer $KEY" http://localhost:8000/v1/documents/doc_...      # status, jobs, pages
curl -H "Authorization: Bearer $KEY" http://localhost:8000/v1/documents/doc_.../ir   # Document IR v1 (409 until parsed)
curl -H "Authorization: Bearer $KEY" http://localhost:8000/v1/documents/doc_.../result  # fields, evidence, line items, flags
curl -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' http://localhost:8000/v1/questions \
  -d '{"question": "When does the agreement expire?", "document_ids": ["doc_..."]}'    # a quote and where it is printed
curl -X DELETE -H "Authorization: Bearer $KEY" http://localhost:8000/v1/documents/doc_...   # needs the scope admin
```

`PP_EXTRACTOR=llm` with `--profile llm` extracts with a language model instead of the rules; `.env.example` explains how
to connect one. The worker itself has no internet access, it reaches the model through a proxy that forwards to that
one address.

Without `document_ids` a question goes to all documents; `doc_type`, `counterparty`, `date_from` and `date_to`
narrow it down. The answer is quoted from a document, with page and box, or it is "Not found in the provided
documents." After 20 s without an answer the API returns 202; ask `GET /v1/questions/{id}` again. Documents
uploaded before M8 become searchable with `ppctl reindex -tenant ten_...`.

Review works over the API too (`GET /v1/review/queue`, `POST /v1/extractions/{id}/review`), with a key that
has the scope `review:write`.

To check a webhook: `X-PaperProof-Signature` is `t=<unix time>,v1=<hex>`, where the hex is the HMAC-SHA256 of
`<t>.<raw body>` with the secret shown when the webhook was created. Refuse old times, and expect the same
`X-PaperProof-Delivery` more than once.

Uploads are checked by content type (PDF, PNG, JPEG, TIFF, DOCX), size, page count and
image dimensions before anything is stored, and deduplicated per tenant by SHA-256.
Terminal failure statuses explain themselves in `status_reason`: `failed_encrypted`,
`failed_corrupt`, `failed_limits`, `failed_unsupported_language` (v1 is English-only).

## Develop

```bash
make test      # Go + Python tests; integration tests use the compose Postgres
make test-worker-image   # full worker suite in the image (qpdf, Tesseract, LibreOffice, Docling)
make bakeoff   # re-run the M2 parser bake-off (50 synthetic docs, ~30 min on CPU)
make eval-parse SUBSET=small   # parse eval documents once (worker image; needs the datasets in data/)
make eval SUBSET=small         # score extraction on them, seconds
make eval-diff A=<run> B=<run> # compare two runs
cd worker && python -m ppeval confidence test/small   # calibration, accepted precision, review rate
cd worker && python -m ppeval qa dev/calibration --limit 30 --out run.jsonl   # questions with known answers
cd worker && python -m ppeval privacy dev --subset medium     # how much personal data is hidden
cd worker && python -m ppeval injection dev    # what text planted in a document can change
make eval-gate                 # the CI check; works from a fresh clone
make lint
make sqlc      # regenerate Go DB code after changing migrations/ or queries
```

## Layout

```
api/         Go API (stdlib net/http, pgx, sqlc) + ppctl operator CLI
worker/      Python worker (uv): queue runner, preflight/parse stages, parsers, extractors;
             ppeval/ is the eval harness
schemas/     JSON Schemas (Document IR v1); Pydantic models are generated from them
web/         React + Vite UI
migrations/  SQL migrations (shared by both services)
deploy/      docker compose, Dockerfiles, Caddy/OTel/Prometheus/Grafana config
evals/       eval subsets, CI gate fixtures and reports
prompts/     versioned LLM prompts
scripts/     smoke test
```
