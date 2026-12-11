# Pipeline Stage Contracts

Every stage implements the same interface (Python):

```python
class Stage(Protocol):
    name: str           # job type
    version: str        # bump on any behaviour change
    def inputs(self, job) -> StageInputs: ...        # loads only what it declares
    def idempotency_key(self, inputs) -> str: ...    # sha256(name, version, input hashes, model/prompt/schema versions)
    def run(self, inputs, ctx) -> StageOutput: ...   # pure w.r.t. DB; writes objects under deterministic keys
    def commit(self, output, tx) -> list[NextJob]: ...  # single transaction: upsert outputs, mark job done, enqueue next
```

Common guarantees:

- **Idempotent**: outputs upserted on natural keys; object keys derived from
  `document_id + stage + idempotency_key`, so a retry overwrites the same object.
- **Atomic hand-off**: outputs, job completion, and next-job enqueue happen in one
  transaction (`commit`). A crash before commit leaves the job to be reclaimed.
- **Records**: `started_at`, `finished_at`, `duration_ms`, `cost_usd`, `versions`,
  `error` (typed: `{code, message, retryable}`).
- **Retry policy**: retryable errors → exponential backoff with full jitter
  (base 5 s, cap 10 min, max 5 attempts); non-retryable → terminal status on document.
- **Limits**: each stage has wall-clock and memory limits; parsing runs in a
  subprocess with `RLIMIT_AS` and a timeout.

---

## 1. upload (api)

| | |
|---|---|
| Input | multipart file or presigned-upload completion; `tenant_id` from auth; optional `batch_id`, `external_ref` |
| Checks | size ≤ `max_file_mb` (streamed, aborted on overflow); MIME by content ∈ {pdf, png, jpeg, tiff, docx}; images: header dims ≤ limit; PDF: cheap page-count probe (trailer `/Count`) ≤ `max_pages` |
| Dedupe | `sha256` computed while streaming; existing `(tenant_id, sha256)` → return existing document (HTTP 200, `deduplicated: true`) |
| Output | object `tenant/{tid}/raw/{sha256}`; `documents` row `received`; `preflight` job |
| Errors | 413 too large, 415 unsupported type (with detected type), 422 limits |

## 2. preflight (worker)

| | |
|---|---|
| Input | raw object + `mime` (job input from upload); sha256 re-verified |
| Steps | Runs in the isolated child ([ADR-0018](adr/0018-m2-preflight-parse-runtime.md)). PDF: `qpdf --requires-password` → `failed_encrypted`; owner-password-only → `qpdf --decrypt`; `qpdf --check` errors → rewrite (repair) → recheck → else `failed_corrupt`. DOCX → PDF via LibreOffice headless (timeout 60 s, throwaway profile dir). PNG/JPEG/TIFF → one page per frame (EXIF orientation applied; PNG/JPEG photos get perspective correction when a page quad is found). Zero pages → `failed_corrupt`; > `max_pages` or a page > 200 in → `failed_limits`. Per page: text chars + image-area coverage → `page_kind`; **orientation is baked into the normalized PDF** (native: dominant text direction, page re-embedded upright with its text layer; scanned: Tesseract OSD, deskew by projection profile, re-encoded image-only at 300 DPI); blank detection; render 200 DPI PNG for the review UI |
| Output | normalized PDF + page PNGs under `tenant/{t}/documents/{d}/preflight/v{n}/`; `pages` rows upserted (stale tail deleted) in the completion transaction; `documents.page_count`, `normalized_pdf_key`; `parse` job carrying the page facts |
| Idempotency key | parse job: `parse` + parse stage version + normalized PDF sha256 + parser fingerprint (name, package version, adapter version) |

## 3. parse (worker)

| | |
|---|---|
| Input | normalized PDF (sha256 re-verified), page facts from preflight, parser name (`PP_PARSER`) |
| Steps | Parser behind `parse.types.Parser` in the isolated child (timeout 120 s + 30 s/page, cap 1 h): `docling` (default, ADR-0019: layout + TableFormer FAST (`PP_DOCLING_TABLE_MODE`, part of the parser fingerprint), Tesseract OCR) or `pymupdf-tesseract` (PyMuPDF text + vector table finder; for page images, OpenCV ruled-grid tables with ruling lines erased before Tesseract OCR; rule-based block types). Shared post-processing: block ids `p{page}_b{nnnn}` + global reading order; repeated text in the top/bottom 12% band on ≥ 50% of pages (min 2) → `header`/`footer`, `boilerplate=true`; a table ending page *p* merges with the table starting page *p+1* when column counts match and the header row repeats (header dropped, `page_nos` = both); clause numbering (`8.2`, `Section 4.1.3`, `ARTICLE IV`) → `section_path`, inherited by following blocks; lingua language ID over non-boilerplate text; JSON-Schema validation |
| Output | IR v1 JSON at `tenant/{t}/documents/{d}/parse/{fingerprint-hash}/ir.v1.json`; `documents.ir_key/ir_version/language`; status `parsed`. Non-English (confidence ≥ 0.5) → `failed_unsupported_language` (IR kept). **Until classify exists (M5), parse is the last stage and enqueues nothing.** |
| Idempotency key | IR object key is derived from the parser fingerprint; re-runs overwrite the same object |

## 4. classify (worker)

| | |
|---|---|
| Input | IR |
| Steps | per page: keyword/layout features → logistic classifier → `{invoice, receipt, contract, other}` + prob; pages with max prob < τ_cls → LLM with enum-constrained output (Haiku-class model). Segment: contiguous pages with the same label, split on "page 1 of N" resets, new invoice numbers, title headings |
| Output | `pages.page_label`, `sub_documents` rows; per sub-document: `redact` (if enabled) or `extract`, plus `index` |
| Idempotency key | IR hash + classifier version (+ prompt/model if LLM used) |

## 5. redact (worker, optional)

| | |
|---|---|
| Input | IR slice for sub-document, tenant redaction entities |
| Steps | Presidio analyzer over block text; replace with stable placeholders `<PERSON_1>`; per-field-type allow list (e.g. keep `ORG`) |
| Output | redacted IR view (object), `redaction_maps` (AES-GCM encrypted); `extract` job |

## 6. extract (worker)

| | |
|---|---|
| Input | IR (or redacted view), doc_type schema, prompt template |
| Steps | build prompt: system = instructions + schema semantics; user = document blocks as `<document><block id="p1_b0007" page="1">…</block></document>`, explicitly labelled as untrusted data. Structured output = extraction schema. Budget check before each call. Invoices: whole doc if ≤ token budget else per page + merge. Contracts: map per section group → reduce |
| Output | raw candidates per field `{value, status, evidence[{block_id, quote}]}`, line items; `llm_calls` rows; `validate` job |
| Failure | invalid JSON / refusal → up to 2 retries → `failed_stage` with reason; budget exceeded → `needs_review` with `BUDGET_EXCEEDED` flag |
| Idempotency key | IR hash + schema version + prompt version + model id |

## 7. validate (worker, deterministic)

| | |
|---|---|
| Steps | normalize (dates → ISO, currency → ISO 4217, amounts → Decimal, percents, durations); ambiguity detection (DD/MM vs MM/DD with locale signals; `$` currency); grounding (`rapidfuzz.partial_ratio` of quote vs block text, plus value-in-quote check); cross-field rules (invoice arithmetic with tolerance, dates order, credit notes; contract rules) |
| Output | normalized values, `validation` results per field, `flags`; `score` job |

## 8. score (worker)

| | |
|---|---|
| Steps | feature vector per field → combiner → isotonic calibrator (artifact versioned in object storage, id stored per extraction). Self-consistency: second extraction run only for fields with pre-calibration score in the uncertain band, within budget |
| Output | `extractions.confidence`, `confidence_features`; `route` job |

## 9. route (worker)

| | |
|---|---|
| Steps | field `auto_accepted` iff confidence ≥ threshold AND no failed validation AND status ≠ ambiguous; sub-document `needs_review` if any field needs review or any `high` flag |
| Output | routing on extractions/sub-documents; if fully auto-accepted → `finalized` + `webhook` job |

## 10. index (worker)

| | |
|---|---|
| Steps | structure-aware chunking (≤ ~800 tokens, clause boundaries, tables kept whole or split by row groups with header repeated); embeddings via interface; FTS via generated column |
| Output | `chunks` rows (upsert by `(sub_document_id, chunk_no, chunker_version, embedding_model)`) |

## 11. qa (worker, high priority)

| | |
|---|---|
| Input | question, scope (document ids / filters), tenant |
| Steps | hybrid retrieve (vector top 50 + FTS top 50) → RRF → rerank top 20 → top 8 to answer model with chunk ids → parse cited answer → verify each citation (chunk was retrieved; supporting sentence fuzzy-matches chunk text) |
| Output | `{answer, citations[{chunk_id, block_ids, page, bbox, quote}], status: answered|not_found}` |

## 12. Output (api)

- `GET /v1/documents/{id}/result` — shape in spec §7; evidence block ids resolved to page + bbox.
- `GET /v1/exports?doc_type=invoice&format=csv|xlsx`.
- Webhook `document.finalized`: body JSON, header `X-PaperProof-Signature: t=<unix>,v1=<hex hmac-sha256(secret, t + "." + body)>`; retries with backoff up to 24 h.

## API surface (v1, summary)

```
POST   /v1/documents                    upload (multipart) → 201/200
POST   /v1/documents/batch              multi-file
GET    /v1/documents?status=&type=      list
GET    /v1/documents/{id}               status + jobs
GET    /v1/documents/{id}/result        final JSON
GET    /v1/documents/{id}/pages/{n}.png page image (authz)
GET    /v1/review/queue                 items needing review
POST   /v1/extractions/{id}/review      {action, value, version}  (409 on version mismatch)
POST   /v1/qa                           {question, document_ids?, filters?}
GET    /v1/exports                      CSV/XLSX
CRUD   /v1/webhooks, /v1/api-keys, /v1/settings
GET    /healthz, /readyz, /metrics
```
