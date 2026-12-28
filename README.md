# paperProof

A self-hostable document-to-decision engine: messy business documents (PDFs, scans,
phone photos, DOCX) in; typed fields with evidence and calibrated confidence, risk
flags, cited answers and a human review loop out.

**Status: M10, every milestone built.** Try the [demo page](https://ar10129.github.io/paperProof/) (made-up
documents, recorded results, nothing to install), or run the whole system on six made-up documents with `make demo`,
also in a free [Codespace](https://codespaces.new/AR10129/paperProof). See [demo/](demo/README.md) for a five-minute tour.

Upload → preflight (encryption/repair checks, DOCX and image conversion, per-page kind, orientation, deskew,
phone-photo perspective) → parse into a layout-aware Document IR v1 (blocks with boxes, OCR confidence, tables merged
across pages, running headers/footers, section numbers) → classify and split → extract fields, line items and contract
clauses, each with the text it came from → validate (arithmetic, dates, evidence) and flag what does not add up or is a
risk → score every field with a calibrated confidence → accept it or send it to a person, who sees the page with the
source marked and accepts, edits or rejects the value with one key. A finished document is announced by a signed
webhook and can be downloaded as JSON or CSV. Questions about one document or all of them are answered with a quote and
its place on the page, never with generated text.

```mermaid
flowchart LR
  U[Browser / API client] -->|upload, review, ask| C[Caddy]
  C --> A[Go API]
  A -->|files| S[(S3: SeaweedFS)]
  A -->|rows, job queue| P[(Postgres + pgvector)]
  W[Python worker] -->|claims jobs| P
  W --> S
  W -->|parse in a sandbox:<br>no network, no secrets| X[Docling, Tesseract,<br>LibreOffice, qpdf]
  W -.->|only if configured| L[llm-egress proxy] -.-> M[language model]
  A -->|signed webhooks| H[your system]
  A & W -->|traces, metrics| O[OTel collector] --> J[Jaeger] & PR[Prometheus] --> G[Grafana]
```

Stages: preflight → parse → understand (classify, split, extract, validate, score) → index (for questions) → review →
done. Each is a job in Postgres (`SELECT … FOR UPDATE SKIP LOCKED`), retried with backoff, idempotent per stage.

## Results

Extraction is done by rules and small linear models, on a CPU, without a language model. Numbers are field F1
unless named otherwise; `test` was scored once per milestone with the rules frozen, and not again after the fixes that
followed M10's first holdout exam. The M4 baseline is the first
working pipeline.

| | M4 baseline | now |
|---|--:|--:|
| `test` (all three types) | 64.3 | **84.5** |
| invoices · receipts · contract fields | | 88.0 · 74.4 · 80.1 |
| line items (row F1) | | 71.2 |
| hallucinated values (value not on the page) | | 4.0% |
| native PDFs · scans and photos | | 88.3 · 80.8 |
| `test_unseen_layout` (invoice templates never seen) | 70.0 | **93.0** |
| `test`, real (not generated) invoices and receipts only, 24 | 57.4 | **74.1** |
| contract clauses (right sentence found) | | 69.6 |
| calibration error (ECE) invoices · contracts · receipts | | 3.0 · 4.6 · 15.8 (56 fields) |
| questions: right when answered · rightly refused | | 86.3% · 92.3% |
| personal data hidden before a model (lines · names) | | 95.4% · 93.0% |
| planted instructions that went unnoticed | | 0 of 714 |
| `real_holdout`: 11 unseen broadcast invoices, checked by a person | | 54.6 |
| the same after fixing what went wrong, on 12 *other* unseen ones | | **90.9** |

**The two holdout exams.** The first showed that our rules misread the invoices of TV and radio stations: 54.6. We fixed
that on other documents, froze the code and took a second exam on 12 invoices from stations not used before: 90.9, where the old
rules get 47.9. All of them are one kind of document in much the same layout, so this says little about invoices in general.
[Details and caveats](evals/reports/m10-final/README.md#the-two-holdout-exams).

**No field is accepted without a person yet.** The bar is that at least 98% of accepted fields are right with 95%
confidence; invoices reach 97.2%, contracts 95.3%, receipts 91.2%. So today every document goes to review, with the
probable errors marked and sorted first. By source, the weakest is receipts from CORD (58.3) and broadcast invoices
from DeepForm (73.3); the strongest are synthetic invoices (89.4) and CUAD contracts (85.2).

**Cost and speed.** $0 per document: nothing is paid for. On a laptop (4 cores, 8 GB, no GPU) parsing (Docling) takes
about 10 s a page (p95 16 s) and 1.5 GB of memory; everything after parsing takes milliseconds. With one worker a
[load test](evals/reports/m10-final/README.md#cost-and-speed) of 100 uploads from 20 clients lost nothing and ran at
5 pages a minute; a 10-page document took 79 s alone (p95 125 s).

What works well: invoices from layouts it has never seen, arithmetic and evidence checks, refusing to answer what is
not in the documents, telling a reader when text tries to instruct a model. Where it fails: real documents score
10 points below the mix (74.1), receipts most (CORD 58.3), and a contract clause in unusual words is missed a third
of the time. More in
[known limitations](evals/reports/m10-final/README.md#known-limitations) and the reports of
[M10](evals/reports/m10-final/README.md), [M9](evals/reports/m9-privacy-security/README.md),
[M8](evals/reports/m8-questions/README.md), [M7](evals/reports/m7-confidence-review/README.md),
[M6](evals/reports/m6-contracts/README.md) and [M5](evals/reports/m5-invoices-receipts/README.md).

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
make demo      # the six made-up documents in demo/, read, with a login to look at them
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
| http://localhost:3000 | Grafana (admin / `GRAFANA_ADMIN_PASSWORD` from `.env`): documents per hour, waiting times, review rate, failures per stage, cost; five alert rules |

## API

```bash
KEY=pp_xxxxxxxx_...
curl -H "Authorization: Bearer $KEY" -F file=@invoice.pdf http://localhost:8000/v1/documents
curl -H "Authorization: Bearer $KEY" http://localhost:8000/v1/documents
curl -H "Authorization: Bearer $KEY" http://localhost:8000/v1/documents/doc_...      # status, jobs, pages
curl -H "Authorization: Bearer $KEY" http://localhost:8000/v1/documents/doc_.../ir   # Document IR v1 (409 until parsed)
curl -H "Authorization: Bearer $KEY" http://localhost:8000/v1/documents/doc_.../result  # fields, evidence, line items, flags
curl -H "Authorization: Bearer $KEY" "http://localhost:8000/v1/documents/doc_.../result?format=csv"  # one row per field and line item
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
python scripts/load_test.py KEYFILE --files 100 --clients 20   # many uploads at once; prints waiting and total times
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
scripts/     smoke test, demo, load test
demo/        six made-up documents and the five-minute demo
```
