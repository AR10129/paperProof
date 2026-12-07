# paperProof — Architecture (M0)

Status: **approved (M0)** · Phase A / Milestone M0 · Last updated 2026-12-06

paperProof is a self-hostable document-to-decision engine. It turns messy business
documents (PDF, scans, phone photos, DOCX) into **typed fields with evidence and
calibrated confidence**, **risk flags**, **cited answers**, and a **human review loop**
whose corrections become eval cases.

Companion documents:

| Doc | Contents |
|---|---|
| [DATA_MODEL.md](DATA_MODEL.md) | Tables, keys, RLS, retention |
| [PIPELINE_CONTRACTS.md](PIPELINE_CONTRACTS.md) | Per-stage inputs, outputs, idempotency keys, failure states |
| [EVAL_PLAN.md](EVAL_PLAN.md) | Datasets, splits, metrics, harness, CI gate |
| [EDGE_CASES.md](EDGE_CASES.md) | Detection → handling → test for every known edge case |
| [adr/](adr/) | One decision record per choice |

---

## 1. Goals and non-goals

**Goals (v1)**
- Invoice, receipt, commercial-contract extraction; everything else classified `other`.
- Every field: `value`, `status` (`found|not_found|ambiguous`), `confidence` (calibrated), `evidence[]` (page, bbox, quote).
- Deterministic validation (arithmetic, dates, currency) and rule-based flags.
- Q&A with verified citations and explicit refusal.
- Review queue with PDF highlight; every correction → `eval_cases`.
- Multi-tenant, self-hostable, PII redaction, retention controls, self-hosted LLM mode.

**Non-goals (v1)**: handwriting-heavy documents, non-English (detected and rejected as
`unsupported_language`, design keeps language as a field everywhere), training models
from scratch, multi-region.

---

## 2. System context

```
              ┌──────────────────────────── browser ────────────────────────────┐
              │  web (React + Vite + TS, pdf.js)                                │
              └───────────────┬─────────────────────────────────────────────────┘
                              │ HTTPS (session cookie / API key)
 API clients ── API key ──►┌──┴──────────────┐
                           │  api (Go)       │── webhooks (HMAC) ──► customer endpoints
                           └──┬───────────┬──┘
                    SQL (pgx) │           │ S3 (presigned PUT/GET)
                           ┌──┴───────┐ ┌─┴──────────┐
                           │ postgres │ │ S3 (local: │
                           │ +pgvector│ │ SeaweedFS) │
                           │          │ └─┬──────────┘
                           └──┬───────┘   │
                 queue: SKIP  │           │
                 LOCKED poll  │           │
                           ┌──┴───────────┴──┐       ┌─────────────────────────┐
                           │ worker (Python) │──────►│ LLM endpoint            │
                           │ sandboxed       │       │ hosted (Claude API) or  │
                           └─────────────────┘       │ self-hosted (vLLM/Ollama)│
                                                     └─────────────────────────┘
      otel-collector ◄── traces/metrics from api + worker ──► prometheus ──► grafana
```

### 2.1 Services

| Service | Language | Responsibility | Never does |
|---|---|---|---|
| `api` | Go 1.23, stdlib `net/http` | Auth (API keys, sessions), upload + dedupe + MIME + limits, enqueue jobs, status, results, review actions, Q&A endpoint (enqueues/awaits `qa` job), exports, webhooks, retention scheduler | Parse documents, call LLMs |
| `worker` | Python 3.12 (`uv`) | Poll queue, run pipeline stages, write results, LLM calls through our own interface | Accept inbound network traffic |
| `web` | React + Vite + TS | Upload, document list, results, review queue, Q&A, labeling mode | Hold secrets |
| `postgres` 16 + pgvector | — | System of record, queue, chunks + vectors + `tsvector` | — |
| `s3` (SeaweedFS locally, ADR-0017) | — | Raw files, normalized PDFs, page images, IR JSON | — |
| `otel-collector`, `prometheus`, `grafana` | — | Traces, metrics, dashboards | — |

Rationale: [ADR-0001](adr/0001-service-split.md). The Go/Python split puts the
security-critical, latency-sensitive edge in a memory-safe, statically typed binary,
and keeps all hostile-file parsing inside one sandboxed container.

### 2.2 Communication

- **Only Postgres and object storage are shared.** No service-to-service RPC between
  api and worker. The queue is a Postgres table (`jobs`) claimed with
  `SELECT … FOR UPDATE SKIP LOCKED` ([ADR-0002](adr/0002-job-queue.md)).
- Large payloads (IR, page images) live in object storage; rows hold the key + SHA-256.
- Q&A is synchronous for the caller: api inserts a `qa` job with high priority and
  waits on `LISTEN/NOTIFY` (timeout → 202 + poll URL).
- Trace context (`traceparent`) is stored on each job row so the worker continues
  the api's trace: **one trace per document** across services.

---

## 3. Pipeline

```
upload → preflight → parse → classify → [redact] → extract → validate → score → route
                                   ↘ index (chunks + embeddings) ──► Q&A
route: auto_accepted | needs_review → review → finalized → export / webhook
```

Each arrow is a **job** with its own row, status, attempts, timings, cost, and the
versions of code/model/prompt/schema it ran with. Full contracts:
[PIPELINE_CONTRACTS.md](PIPELINE_CONTRACTS.md).

| # | Stage | Where | Deterministic? | Output |
|---|---|---|---|---|
| 1 | upload | api | yes | `documents` row, raw object |
| 2 | preflight | worker | yes | normalized PDF, `pages` rows, page images |
| 3 | parse | worker | yes (OCR models pinned) | Document IR v1 (object storage) |
| 4 | classify | worker | heuristics + LLM for uncertain | `sub_documents` with label + confidence |
| 5 | redact (optional) | worker | yes (Presidio) | redacted IR view + encrypted mapping |
| 6 | extract | worker | LLM, strict schema, no tools | raw field candidates |
| 7 | validate | worker | yes | normalized values, rule results, grounding scores, flags |
| 8 | score | worker | yes (calibrator artifact) | calibrated confidence per field |
| 9 | route | worker | yes | `auto_accepted` / `needs_review` per field + doc |
| 10 | index | worker | embeddings via interface | `chunks` rows |
| 11 | output | api | yes | result JSON, CSV/XLSX, webhook |

### 3.1 Key invariants

1. **Everything after parse reads only the IR.** Parsers are swappable (bake-off, cloud
   backend) without touching extraction ([ADR-0005](adr/0005-parsing-stack.md)).
2. **Stages are idempotent.** Output rows are keyed by `(sub_document_id, stage,
   input_hash, versions_hash)`; re-running with the same inputs is a no-op upsert.
3. **Resumable.** A document's progress is the set of completed jobs; a crash
   re-queues only the stage that was running (expired `locked_at`).
4. **No guesses.** A field without grounded evidence is `not_found` or downgraded;
   evidence that fails the fuzzy grounding check lowers confidence and routes to review.
5. **Money is decimal, dates are ISO 8601, currency is ISO 4217** — never floats, never
   locale strings ([ADR-0011](adr/0011-normalization.md)).
6. **Document text is data.** It is always inside delimiters, never in the system
   prompt, the extraction call has no tools, and outputs are schema-validated and then
   re-validated deterministically ([ADR-0007](adr/0007-llm-interface.md)).
7. **Every LLM call is recorded** in `llm_calls`: model, model version, prompt template
   version, schema version, sampling settings, tokens in/out, latency, cost.
8. **Budgets are enforced before spending.** Each document has a token/cost budget; the
   LLM client checks remaining budget before each call and stops with
   `budget_exceeded → needs_review`.

---

## 4. Document IR (v1)

Canonical, versioned JSON (`schemas/ir/document_ir.v1.json`; Pydantic models generated
into `worker/paperproof_worker/ir/models.py`). Coordinates are PDF points in the
**upright display space of the normalized PDF**, origin top-left, `[x0, y0, x1, y1]`.
Preflight bakes orientation and deskew into the normalized PDF
([ADR-0018](adr/0018-m2-preflight-parse-runtime.md)), so these are exactly the
coordinates pdf.js renders; `rotation`/`deskew_angle` only record what was corrected.

```jsonc
{
  "ir_version": "1.0",
  "document_id": "doc_01J…",
  "source_sha256": "…", "normalized_pdf_sha256": "…",
  "parser": {"name": "docling", "version": "docling 2.x / adapter 1", "ocr": "tesseract 5.5.0", "config_hash": "…"},
  "language": {"code": "en", "confidence": 0.98},
  "pages": [{"page_no": 1, "width": 612, "height": 792, "rotation": 0,
             "page_kind": "native_text|scanned|mixed", "deskew_angle": 0.0,
             "blank": false, "ocr_used": false, "image_key": "…", "dpi": 200}],
  "blocks": [{"block_id": "p1_b0007", "page_no": 1,
              "type": "heading|paragraph|table|list|kv|header|footer",
              "text": "Invoice No: INV-20391", "bbox": [412, 88, 520, 104],
              "reading_order": 7, "ocr_confidence": 0.97 /* null for native */,
              "section_path": ["8", "8.2"], "boilerplate": false, "table_id": null,
              "spans": [{"text": "INV-20391", "bbox": [470, 88, 520, 104], "conf": 0.98}]}],
  "tables": [{"table_id": "t3", "page_nos": [2, 3], "n_rows": 14, "n_cols": 4, "header_rows": 1,
              "merged_from": ["t3.p2", "t3.p3"],
              "cells": [{"row": 0, "col": 0, "row_span": 1, "col_span": 1,
                         "text": "Qty", "bbox": [..], "page_no": 2, "is_header": true}]}]
}
```

`block_id` is stable for a given `(normalized PDF, parser fingerprint)`; evidence
references block ids, and the api resolves them to `page + bbox` when serving results.
A table block points at its table via `table_id`; every page piece of a merged table
has its own block with the same `table_id`.

---

## 5. Extraction, validation, confidence

- **Schemas**: one JSON Schema per doc type in `/schemas/extraction/` (`invoice.v1.json`,
  `receipt.v1.json`, `contract.v1.json`), the single source of truth for Go validation,
  generated Pydantic models, the LLM's structured-output schema, and the review UI form
  ([ADR-0006](adr/0006-schemas.md)).
- Every field: `{value, status, evidence: [{block_id, quote}]}`. The LLM never emits
  confidence; confidence is computed.
- **Invoices/receipts**: whole document when under the token budget, else per page +
  deterministic line-item merge (dedupe by row text + amount + page continuity).
- **Contracts**: section map from `section_path` → map step per section group →
  reduce step that resolves conflicts and applies precedence (amendment > base,
  later date > earlier, exhibit terms included). The reduce output records which
  sub-document/section is authoritative per field.
- **Validation** (pure Python, no LLM): normalization, cross-field rules, credit-note
  awareness, ambiguity detection (dates, `$`), grounding with `rapidfuzz`
  ([ADR-0008](adr/0008-grounding.md)).
- **Confidence**: features = OCR confidence of evidence span, grounding score,
  validation pass/fail, self-consistency agreement (second run only for uncertain
  fields), field prior. Combined by a logistic model, then **isotonic calibration** on
  `dev`; the review threshold is picked from the review-rate vs auto-accept-error curve
  ([ADR-0009](adr/0009-confidence-calibration.md)).

## 6. Q&A

Structure-aware chunks (clauses for contracts, table-aware for financial docs) with
`chunk → block_ids`. Hybrid retrieval: pgvector cosine + Postgres FTS, fused by RRF
(k=60), metadata filters, cross-encoder rerank. The answer model must cite chunk ids;
each citation is verified (cited text must be in a retrieved chunk and fuzzy-support the
claim span). Low retrieval score or failed verification → **"Not found in the provided
documents."** ([ADR-0010](adr/0010-retrieval.md)).

## 7. Security and privacy

| Threat | Control |
|---|---|
| Hostile files (PDF/zip/image bombs, parser exploits) | Content MIME sniffing + limits at upload; worker container non-root, read-only FS, seccomp default, no inbound ports, egress allow-list (LLM endpoint + object storage), CPU/mem/time limits per stage (subprocess with `rlimit` + wall-clock timeout); `PIL.Image.MAX_IMAGE_PIXELS` set |
| Prompt injection | Delimited data blocks, instructions only in system prompt, strict structured output, no tools in extract, deterministic re-validation, injection eval set with tracked pass rate |
| Cross-tenant access | `tenant_id` on every table + Postgres RLS using `SET LOCAL app.tenant_id`; app role is not table owner and has no `BYPASSRLS` |
| Credential leakage | API keys stored as SHA-256 of a 256-bit random secret (prefix shown for lookup); secrets only from env/secret store |
| PII to external LLM | Optional Presidio redaction with stable placeholders; mapping encrypted (AES-GCM, key from env/KMS); re-insertion only for authorized roles |
| Data retention | Nightly retention job deletes raw/IR/images/chunks past tenant retention; deletions written to `audit_log` |
| Training on customer data | Not done. Stated in README. Hosted LLM used under a no-training API agreement |
| Transport / at rest | TLS terminated at reverse proxy (Caddy in compose); object-storage SSE + Postgres volume encryption in prod |

## 8. Observability

- OpenTelemetry SDKs in Go and Python, OTLP to collector. Spans: `http.request`,
  `job.<stage>`, `llm.call`, `db.query` (sampled), `s3.*`.
- Prometheus metrics: `jobs_total{stage,status}`, `job_duration_seconds{stage}`,
  `llm_tokens_total{model,direction}`, `llm_cost_usd_total{model}`,
  `queue_depth{stage}`, `review_queue_size`, `fields_routed_total{decision}`.
- Grafana dashboards (M10): throughput, latency p50/p95 per page/doc, cost per doc,
  review rate, failure rate per stage.
- Optional Langfuse behind the same LLM interface hook (off by default).

## 9. Deployment

- `make up` → docker compose: api, worker (×N), web (Caddy), postgres, s3 (SeaweedFS), otel-collector, jaeger,
  prometheus, grafana. Migrations run by a one-shot `migrate` container.
- Self-host LLM profile: `docker compose --profile selfhost up` adds Ollama (dev) /
  vLLM (GPU) and points the worker's LLM client at it.
- Demo: single VM, public/synthetic data only.

## 10. Repository layout

```
/api         Go service (cmd/api, internal/{http,queue,store,auth,webhook,retention}, sqlc/)
/worker      Python worker (paperproof_worker/{stages,ir,llm,extract,validate,score,rag,redact})
/web         React + Vite review UI
/schemas     JSON Schemas: ir/, extraction/, api/
/prompts     Versioned prompt templates (extract_invoice.v1.md …)
/migrations  SQL migrations (golang-migrate)
/data        scripts/, scrapers/, synthetic/, manifests/, LICENSES.md
/evals       harness, metrics, reports/, injection_set/
/deploy      docker-compose.yml, Dockerfiles, otel/prometheus/grafana config
/docs        this folder
Makefile     up, down, test, lint, eval, eval-diff, seed, data-download, synth
```

## 11. Milestone map

| Milestone | Exit criteria |
|---|---|
| M0 Architecture | This doc set reviewed and approved |
| M1 Skeleton | compose up; upload → raw stored → job → worker picks up → status; health; one trace across api+worker; CI lint+tests |
| M2 Preflight + Parse | IR v1; parser bake-off ADR on 50 docs |
| M3 Data | downloaders, unified format, synthetic generator, splits, scrapers, pre-labeling, labeling tool |
| M4 Eval harness + baseline | metrics, reports, eval-diff, CI gate, baseline numbers |
| M5 Invoices & receipts | extraction + validation + grounding + flags; numbers vs baseline |
| M6 Contracts | map-reduce, CUAD-aligned fields, amendments, risk flags |
| M7 Confidence + review | calibration, threshold from curve, review UI, audit, corrections → eval |
| M8 Q&A | chunking, hybrid + RRF, rerank, citation verification, refusal evals |
| M9 Privacy & security | Presidio, retention, RLS tests, sandbox hardening, injection evals, self-host mode comparison |
| M10 Production readiness | dashboards, load test, demo deploy, README, final eval table |

## 12. M0 review decisions (2026-12-06)

1. **Models**: provider-agnostic interface. Extraction model chosen in M4 by running the
   baseline with `claude-sonnet-5-5` and `claude-opus-5-5` (accuracy vs cost/doc), recorded
   in an ADR. Haiku 5.5 for page-type tie-breaks. Holdout pre-labeler is a non-Anthropic
   model ([ADR-0007](adr/0007-llm-interface.md)).
2. **Determinism**: no temperature on Claude models; exact version pinning, versions
   stored with every result, response cache for evals (ADR-0007; spec amended).
3. **Docling**: provisional until the M2 bake-off ([ADR-0005](adr/0005-parsing-stack.md)).
4. **Auth**: username/password (argon2id), secure HttpOnly session cookies, hashed API
   keys; SSO later ([ADR-0012](adr/0012-ids-and-conventions.md)).
5. **Demo hosting**: single VM + Docker Compose ([ADR-0016](adr/0016-demo-hosting.md)).
