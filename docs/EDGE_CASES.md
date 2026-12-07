# Edge-Case Register

Each row: **detection → handling → test**. "M" = milestone where the test lands.
Status: `planned` until a test exists, then `tested` or `accepted-risk` (with reason).

| # | Edge case | Detection | Handling | Test (M) | Status |
|---|---|---|---|---|---|
| 1 | Duplicate upload | sha256 while streaming | unique(tenant_id, sha256) → return existing doc, `deduplicated:true` | api `TestDuplicateUploadIsDeduplicated`, `TestTenantIsolation`; smoke (M1) | tested |
| 2 | Encrypted PDF | `qpdf --check` / `--is-encrypted` | `failed_encrypted`, message asks for unlocked file | `test_password_protected_pdf`, `test_owner_password_only_pdf_is_decrypted`, `test_encrypted_pdf_fails_preflight_without_parse` (M2) | tested |
| 3 | Corrupted PDF | qpdf errors | qpdf rewrite repair → retry; else `failed_corrupt` with reason | `test_broken_xref_is_repaired`, `test_truncated_pdf_fails_or_repairs_without_crashing`, `test_corrupt_docx` (M2) | tested |
| 4 | Disguised file | content MIME ≠ extension | trust content; reject non-allowed types with detected type | upload `TestInspect` (exe-as-pdf, zip-as-docx, html); api `TestUploadRejections`; smoke (M1) | tested |
| 5 | Huge file / pages / image | streamed size, page-count probe, image header dims; worker rlimits | 413/422 at upload; worker kills subprocess on limit → `failed_limits` | upload-side: `TestInspect` size/pixels/page-probe, api 413 test (M1); worker: `test_isolate.py` (timeout, RLIMIT_AS, crash, tool process trees killed), `test_page_limit`, `test_undecodable_image` (M2) | tested |
| 6 | Rotated / skewed scans | Tesseract OSD; Hough/projection deskew | rotate + deskew before OCR; angle stored | `test_rotated_scan_is_turned_upright`, `test_display_rotation_on_native_page_is_baked_in`, `test_skewed_scan_is_deskewed`, `test_estimate_skew_recovers_angle` (M2) | tested |
| 7 | Mixed native + scanned | per-page text coverage + image ratio | per-page `page_kind`, per-page parse | `test_mixed_page`, `test_page_kind_rules` (M2) | tested |
| 8 | Multiple docs in one PDF | page-level labels, page-1-of-N resets, new invoice numbers | split into `sub_documents` | 3 invoices concatenated; invoice+contract (M5) | planned |
| 9 | Tables across pages | repeated header row signature | merge into one table with `page_nos` | `test_multipage_table_is_merged`, `test_table_merge_on_repeated_header`, `test_table_no_merge_without_repeated_header_or_with_text_between` (M2) | tested |
| 10 | Repeated headers/footers | same normalized text ± position on ≥ 50% of pages | `boilerplate=true`, excluded from extraction/chunks | `test_contract_running_header_footer_and_sections`, `test_boilerplate_needs_repetition_in_band`, `test_single_page_never_boilerplate` (M2) | tested |
| 11 | Low OCR confidence | span confidence in IR | feature in confidence → review | degraded synthetic set (M7) | planned |
| 12 | Missing field | GT absent | `not_found` required; hallucination metric | synthetic with optional fields dropped (M4) | planned |
| 13 | Ambiguous dates | both parts ≤ 12, no locale signal | `ambiguous` → review | table tests (M5) | planned |
| 14 | Ambiguous `$` | symbol without code/country | context resolver else `ambiguous` | CAD/AUD/USD fixtures (M5) | planned |
| 15 | Credit notes / negatives | doc title, negative totals | schema allows negatives; rules sign-aware | synthetic credit notes (M5) | planned |
| 16 | Rounding differences | arithmetic delta | tolerance (ADR-0011) | unit tests (M5) | planned |
| 17 | Long contracts | token estimate > budget | section map-reduce | 100+ page EDGAR contract (M6) | planned |
| 18 | Amendments override base | doc title "Amendment", references to base agreement | precedence in reduce; conflict flag | base + amendment fixture (M6) | planned |
| 19 | Key terms in exhibits | section_path includes exhibits/schedules | include in section map | CUAD sample with exhibit terms (M6) | planned |
| 20 | Non-English | language ID on IR text | `failed_unsupported_language` | `test_language_detection`, `test_foreign_language_is_terminal` (M2) | tested |
| 21 | Prompt injection | — (assume always present) | delimiters, no tools, strict schema, deterministic validation | injection set pass rate (M9, smoke M5) | planned |
| 22 | Invalid JSON / refusal | schema validation, `stop_reason` | 2 retries → `failed_stage` with reason | mocked adapter (M5) | planned |
| 23 | LLM outage / rate limit | 429/5xx/overloaded | backoff + jitter, fallback model, job stays queued | fault-injection adapter (M5) | planned |
| 24 | Non-determinism | self-consistency disagreement | pin model ids, store versions, response cache for evals | repeat-run variance report (M7) | planned |
| 25 | Cost blow-up | pre-call budget check | stop → `needs_review` + `BUDGET_EXCEEDED` | low-cap fixture (M5) | planned |
| 26 | Redaction breaks extraction | eval arm on/off | per-field-type entity allow list | redaction eval arm (M9) | planned |
| 27 | Worker crash mid-stage | expired lease | reaper requeues; idempotent stages | worker `test_expired_lease_is_reaped_and_stale_worker_cannot_commit`, `test_reaper_dead_letters_when_out_of_attempts` (M1) | tested |
| 28 | Two workers same job | — | SKIP LOCKED + unique idempotency_key | worker `test_concurrent_claims_never_share_a_job` (8 workers × 20 jobs) (M1) | tested |
| 29 | Reviewer conflict | version mismatch | 409 + UI refetch/diff | api test (M7) | planned |
| 30 | Silent quality regression | CI eval gate | fail PR beyond tolerance | gate test with injected regression (M4) | planned |
| 31 | Unanswerable question | low rerank score / failed citations | "Not found in the provided documents." | unanswerable Q set (M8) | planned |
| 32 | Unsupported citation | citation verification | drop claim or refuse; citation precision metric | adversarial Q set (M8) | planned |
| 33 | Overfit to synthetic layouts | unseen-layout gap | held-out-layout split + real holdout | report gap (M4+) | planned |
| 34 | Scraper blocked / site changes | 429/403, parse failures | throttle, backoff, cache, resume; saved-HTML fixture tests | scraper unit tests (M3) | planned |
| 35 | One vendor dominates holdout | MinHash near-dups, per-source counts | dedupe, stratify, per-source caps | manifest distribution check (M3) | planned |
| 36 | Docs in LLM training data | publication date vs model cutoff | prefer post-cutoff; report recent vs older | report slice (M3/M10) | planned |
| 37 | Wrong pre-labels | labeler disagreement, deterministic checks | `disputed`, owner verification, verified-only scoring | correction-rate report (M3) | planned |
| 38 | PII in public demo docs | Presidio | burn-in redaction + strip text layer + extraction test | redaction leak test (M9) | planned |
| 39 | Phone photo with perspective/background | page contour detection | perspective correction in preflight; else low OCR conf → review | `test_phone_photo_gets_perspective_correction`, `test_find_page_quad_on_photo` (M2) | tested |
| 40 | Image-only PDF with garbage text layer (bad prior OCR) | text layer vs OCR disagreement | treat page as scanned, re-OCR | `test_garbage_text_layer_is_treated_as_scanned` (M2) | tested |
| 41 | Zero-page / blank pages | page count 0; near-empty pages | fail empty docs; mark blank pages, skip extraction | `test_zero_page_pdf`, `test_blank_page_detected`, `test_blank_page_has_no_blocks`, `test_blank_detection`, `test_outlined_text_page_is_ocred_not_blank`, `test_outlined_text_is_recovered_by_ocr` (vector-outlined text is OCRed, not blank) (M2) | tested |
| 42 | Retention deletes doc under review | retention job checks status | skip docs with open reviews for 7-day grace, log | retention test (M9) | planned |
| 43 | Webhook endpoint down / slow | non-2xx / timeout | exponential retries up to 24 h, then `dead` + visible in UI | httptest server (M5) | planned |
| 44 | Mixed currencies on one invoice | multiple currency codes | per-amount currency; flag `MIXED_CURRENCY` | synthetic (M5) | planned |
