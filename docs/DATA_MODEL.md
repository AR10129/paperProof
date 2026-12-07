# Data Model (v1)

PostgreSQL 16 + pgvector. Migrations in `/migrations` (golang-migrate). Go access via
`sqlc`-generated code over `pgx`; Python access via `psycopg` 3 with hand-written SQL
in one module (`worker/paperproof_worker/store/`).

## Conventions

- **IDs**: prefixed ULIDs stored as `text` (`doc_01J…`, `job_01J…`) — sortable by
  creation time, readable in logs ([ADR-0012](adr/0012-ids-and-conventions.md)).
- Every table has `tenant_id text not null` (except `tenants`) and an RLS policy
  `USING (tenant_id = current_setting('app.tenant_id'))`. The app role does not own
  tables and lacks `BYPASSRLS`. A separate `pp_maintenance` role (retention, migrations)
  is used only by the retention job and migrations.
- Timestamps `timestamptz`, default `now()`.
- Money: `numeric(20,6)` + `char(3)` currency. Never `float`.
- Mutable rows that humans edit have `version int` for optimistic locking.
- Append-only tables (`audit_log`, `llm_calls`, `eval_results`) get
  `REVOKE UPDATE, DELETE` from the app role.

## Entity overview

```
tenants ─┬─ users
         ├─ api_keys
         ├─ tenant_settings (1:1)
         └─ documents ─┬─ pages
                       ├─ jobs
                       ├─ sub_documents ─┬─ extractions ── reviews
                       │                 ├─ line_items
                       │                 └─ flags
                       ├─ chunks
                       └─ llm_calls
eval_cases ── eval_results ── eval_runs
audit_log (everything)
redaction_maps (sub_document → encrypted mapping)
webhook_endpoints ── webhook_deliveries
```

## Tables

### tenants / users / api_keys / tenant_settings

| Table | Columns |
|---|---|
| `tenants` | `id`, `name`, `created_at` |
| `users` | `id`, `tenant_id`, `email` (citext, unique per tenant), `password_hash` (argon2id), `role` (`admin|reviewer|viewer`), `created_at`, `disabled_at` |
| `api_keys` | `id`, `tenant_id`, `prefix` (first 8 chars, unique), `key_hash` (sha256), `name`, `scopes text[]`, `rate_limit_per_min`, `created_at`, `last_used_at`, `revoked_at` |
| `tenant_settings` | `tenant_id` PK, `redaction_enabled bool`, `redaction_entities text[]`, `review_threshold numeric` (null = use calibrated default), `retention_days int`, `llm_backend` (`hosted|selfhost`), `max_cost_usd_per_doc numeric`, `max_pages int`, `max_file_mb int`, `date_locale_hint text`, `version int` |

### documents / pages / sub_documents

| Table | Columns |
|---|---|
| `documents` | `id`, `tenant_id`, `sha256`, `original_filename`, `mime`, `size_bytes`, `page_count`, `raw_key`, `normalized_pdf_key`, `ir_key`, `ir_version`, `status` (see below), `status_reason`, `language`, `cost_usd numeric`, `trace_id`, `batch_id`, `created_at`, `finalized_at`, `deleted_at`. **unique(tenant_id, sha256)** |
| `pages` | `document_id`, `page_no`, `tenant_id`, `width`, `height` (normalized, upright), `rotation` (clockwise correction applied), `deskew_angle`, `page_kind`, `blank`, `image_key`, `text_coverage`, `image_coverage`, `page_label` (classify output), `page_label_conf`. PK `(document_id, page_no)`. Written by preflight (migration 000003, M2); forced RLS like every tenant table |
| `sub_documents` | `id`, `tenant_id`, `document_id`, `page_start`, `page_end`, `doc_type` (`invoice|receipt|contract|other`), `doc_type_confidence`, `doc_type_source` (`heuristic|llm|human`), `status`, `precedence_rank` (contracts), `schema_version`, `version` |

`documents.status`: `received → preflighting → parsing → classifying → extracting →
validating → scoring → auto_accepted | needs_review → finalized`, plus terminal
`failed_encrypted | failed_corrupt | failed_limits | failed_unsupported_language |
failed_stage`. Document status is derived from its sub-documents and jobs, written by
the stage that completes.

### jobs (queue)

| Column | Notes |
|---|---|
| `id`, `tenant_id`, `document_id`, `sub_document_id` (nullable) | |
| `type` | `preflight|parse|classify|redact|extract|validate|score|route|index|qa|webhook|retention` |
| `status` | `queued|running|succeeded|failed|dead|cancelled` |
| `priority` | small int; `qa` = high |
| `run_after` | for backoff |
| `attempts`, `max_attempts` | default 5 |
| `locked_by`, `locked_at`, `lease_seconds` | lease expiry → requeue |
| `idempotency_key` | `sha256(type, inputs, versions)`, **unique** |
| `input jsonb`, `output jsonb`, `error jsonb` | |
| `versions jsonb` | code, parser, model, prompt, schema |
| `traceparent` | W3C trace context |
| `started_at`, `finished_at`, `duration_ms`, `cost_usd` | |

Index: `(status, priority desc, run_after) where status='queued'`. Claim query:

```sql
UPDATE jobs SET status='running', locked_by=$1, locked_at=now(), attempts=attempts+1
WHERE id = (
  SELECT id FROM jobs
  WHERE status='queued' AND run_after <= now() AND type = ANY($2)
  ORDER BY priority DESC, run_after
  FOR UPDATE SKIP LOCKED LIMIT 1)
RETURNING *;
```

A reaper resets `running` jobs whose `locked_at + lease_seconds < now()` to `queued`
(or `dead` once `attempts >= max_attempts`). Workers heartbeat `locked_at` during long
stages.

### extractions / line_items / flags / reviews

| Table | Columns |
|---|---|
| `extractions` | `id`, `tenant_id`, `sub_document_id`, `field` (dotted path), `value jsonb` (normalized), `raw_value jsonb` (as extracted), `status` (`found|not_found|ambiguous`), `confidence numeric`, `confidence_features jsonb`, `evidence jsonb` (`[{block_id,page,bbox,quote,grounding_score}]`), `route` (`auto_accepted|needs_review`), `review_reason text[]`, `final_value jsonb`, `final_source` (`model|human`), `model`, `prompt_version`, `schema_version`, `llm_call_id`, `version`. **unique(sub_document_id, field)** |
| `line_items` | `id`, `tenant_id`, `sub_document_id`, `row_no`, `fields jsonb` (each field same shape as an extraction), `page_no`, `table_id` |
| `flags` | `id`, `tenant_id`, `sub_document_id`, `code` (e.g. `TOTAL_MISMATCH`, `UNCAPPED_LIABILITY`), `severity` (`low|medium|high`), `message`, `evidence jsonb`, `source` (`rule|model`), `rule_version` |
| `reviews` | `id`, `tenant_id`, `extraction_id`, `reviewer_id`, `action` (`accept|edit|not_present`), `before jsonb`, `after jsonb`, `extraction_version`, `created_at` |

### chunks (Q&A)

| Column | Notes |
|---|---|
| `id`, `tenant_id`, `document_id`, `sub_document_id` | |
| `text`, `block_ids text[]`, `page_nos int[]`, `section_path text[]`, `chunk_kind` (`clause|table|paragraph_group`) | |
| `embedding vector(D)` | D fixed per embedding model; model recorded in `embedding_model` |
| `tsv tsvector` | generated `to_tsvector('english', text)` |
| `metadata jsonb` | doc_type, counterparty, dates |

Indexes: HNSW on `embedding` (cosine), GIN on `tsv`, btree on `(tenant_id, document_id)`.

### llm_calls (append-only)

`id`, `tenant_id`, `document_id`, `job_id`, `purpose` (`classify|extract|reduce|answer|selfcheck|prelabel`),
`provider`, `model`, `model_version`, `prompt_template`, `prompt_version`, `schema_version`,
`params jsonb` (effort, max_tokens, any sampling params), `input_tokens`, `output_tokens`,
`cache_read_tokens`, `latency_ms`, `cost_usd`, `stop_reason`, `request_hash`,
`response_key` (object storage, for replay/debug), `created_at`.

### audit_log (append-only)

`id bigserial`, `tenant_id`, `actor_type` (`user|api_key|system`), `actor_id`,
`action`, `target_type`, `target_id`, `before jsonb`, `after jsonb`, `ip`, `created_at`.

### Eval tables

| Table | Columns |
|---|---|
| `eval_cases` | `id`, `tenant_id` (system tenant for public data), `doc_ref` (file path or document_id), `source` (`cuad|docile|sroie|synthetic|real_holdout|human_correction|injection`…), `doc_type`, `split`, `ground_truth jsonb`, `meta jsonb` (layout id, degradation params, native/scanned, pub date), `verified_by`, `verified_at`, `created_at` |
| `eval_runs` | `id`, `split`, `subset`, `git_sha`, `versions jsonb`, `started_at`, `finished_at`, `summary jsonb`, `cost_usd` |
| `eval_results` | `run_id`, `case_id`, `field`, `predicted jsonb`, `expected jsonb`, `match` (`exact|tolerant|partial|miss|hallucinated|correct_not_found`), `score numeric`, `confidence`, `routed`, `latency_ms`, `cost_usd` |

### Redaction / webhooks

| Table | Columns |
|---|---|
| `redaction_maps` | `sub_document_id` PK, `tenant_id`, `ciphertext bytea`, `nonce bytea`, `key_id`, `entities text[]` |
| `webhook_endpoints` | `id`, `tenant_id`, `url`, `secret_enc`, `events text[]`, `active` |
| `webhook_deliveries` | `id`, `tenant_id`, `endpoint_id`, `event`, `payload jsonb`, `attempts`, `next_attempt_at`, `last_status`, `delivered_at` |

## Retention

Nightly `retention` job (as `pp_maintenance`): for documents with
`created_at < now() - retention_days`, delete objects (raw, normalized, images, IR,
LLM response bodies), `chunks`, `redaction_maps`; set `documents.deleted_at`; keep
extraction/flag metadata only if the tenant opts in to `keep_results`; write one
`audit_log` row per document.
