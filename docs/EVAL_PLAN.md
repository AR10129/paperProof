# Evaluation Plan

Evals come before sophisticated extraction. M4 ships the harness + a deliberately naive
baseline (one prompt, whole document, no validation/grounding/calibration); every later
milestone reports deltas against it.

## 1. Datasets

| Domain | Dataset | Role | Split use | License note |
|---|---|---|---|---|
| Invoices | DocILE (KILE + LIR) | primary invoice benchmark incl. line items | dev/test | research license — check commercial terms |
| Invoices | Deepform, RealKIE (FCC) | real labeled invoices | test | per dataset |
| Invoices | Synthetic (ours) | known GT, edge cases, unseen layouts | dev/test/test_unseen_layout | ours |
| Receipts | SROIE, CORD | scanned receipts | dev/test | research |
| Contracts | CUAD | 41 clause categories | dev/test | CC BY 4.0 |
| Contracts | Kleister-NDA, EDGAR EX-10 | long contracts, parsing, Q&A | test / robustness | public record |
| Financial | 10-K/10-Q + XBRL facts | table extraction GT | test | public record |
| Q&A | FinanceBench, DocVQA | Q&A accuracy | test | per dataset |
| Classification / OCR | RVL-CDIP, FUNSD | page classification, noisy scans | dev/test | research |
| Real holdout | FCC public files, EDGAR, UCSF IDL (scraped) | final numbers only | real_holdout | public record; redacted before demo |
| Security | Injection set (ours) | injection resistance | test | ours |

Each dataset: downloader in `data/scripts/` with checksums + manifest; license in
`data/LICENSES.md`; never committed. Unified case format:

```json
{"doc_id": "...", "source": "docile", "doc_type": "invoice", "file_path": "...",
 "ground_truth": {"invoice_number": "INV-1", "total_amount": {"amount": "10.00", "currency": "EUR"}},
 "split": "dev", "meta": {"layout_id": "...", "page_kind": "scanned", "degradation": {...}, "published": "2025-03-01"}}
```

## 2. Splits (fixed by versioned manifest `data/manifests/splits.v1.json`)

| Split | Purpose | Rule |
|---|---|---|
| `dev` | prompt iteration, thresholds, calibration, error analysis | free use |
| `test` | milestone numbers | run only at milestone end and in CI gate subset |
| `test_unseen_layout` | overfitting check | synthetic templates and DocILE layout clusters never in dev |
| `real_holdout` | final trustworthy numbers | never opened during development; source-level separation (station/filer/collection); prefer post-cutoff publication dates; only owner-verified labels count |

## 3. Metrics

| Area | Metrics |
|---|---|
| Fields | per-field P/R/F1; exact match after normalization; amount tolerance ±0.01; ANLS for free text; **correct-not_found rate**; **hallucination rate** (value emitted where GT is absent) reported separately |
| Line items / tables | row-level F1 (Hungarian matching on row similarity), cell-level F1 |
| Classification | accuracy, macro-F1, confusion matrix incl. `other`; split accuracy for multi-doc PDFs |
| Confidence | ECE (15 bins), reliability diagram, review-rate vs auto-accept-error curve, **straight-through rate** |
| Q&A | recall@k (k=5,10), citation precision, answer correctness, correct-refusal rate. If LLM judge: validated on ≥100 human judgments, agreement (Cohen's κ) reported |
| Security | injection pass rate (field values unchanged vs clean twin) |
| Redaction | F1 delta on/off; PII recall on labeled sample |
| Ops | latency p50/p95 per page and per doc (native vs scanned separately), cost/doc, failure rate per stage |

Every metric sliced by doc type, source, native vs scanned, degradation level, seen vs
unseen layout, and (holdout) recent vs older.

## 4. Harness

- `make eval SPLIT=dev SUBSET=small` → runs the real pipeline (same worker code path,
  in-process runner) over cases; writes `eval_runs` + `eval_results`; prints summary;
  writes `evals/reports/<run_id>.md` + `.html` with worst failures (page image + evidence).
- `make eval-diff A=<run> B=<run>` → per-metric deltas with bootstrap 95% CIs and
  per-case regressions.
- LLM responses cached by request hash, so re-scoring after metric changes is free and
  CI runs are reproducible; `--no-cache` for real measurements.
- CI: PR runs ~50-doc stratified subset; fails if any key metric drops beyond tolerance
  (field F1 −1.5 pts, hallucination +0.5 pts, injection pass rate any drop, ECE +0.02).
  Nightly: full `dev` + `test`.

## 5. Error analysis loop

After each milestone: sample 30 failures from `dev`, label root cause
(parsing / OCR / classification / extraction / normalization / grounding / GT error),
write `docs/ERROR_ANALYSIS_M<n>.md`, fix the largest category first.

## 6. Real holdout labeling

1. Pre-label with a model different from the pipeline (ADR-0007), with evidence quotes.
2. Auto-verify: quote exists in IR, arithmetic holds, dates parse; labeler disagreement → `disputed`.
3. Owner verification in the review UI's labeling mode, disputed first; target 1–2 min/doc;
   record `verified_by`, `verified_at`.
4. Only verified labels count; report correction rate of the pre-labeler.
