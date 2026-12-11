# ADR-0019: Parser bake-off result: Docling is the default parser

- Status: accepted
- Date: 2026-12-07
- Resolves the open question in ADR-0005. Builds on ADR-0018 (preflight and parse runtime).

## Context
ADR-0005 picked Docling provisionally and asked for a bake-off against at least one
alternative on about 50 mixed documents, measuring text accuracy, table accuracy and speed.
The parser sits behind the `Parser` protocol (`worker/paperproof_worker/parse/types.py`).
Both contenders write the same Document IR v1, so the choice is a config value
(`PP_PARSER`), not a code fork.

## Method
- **Corpus:** 50 synthetic documents with exact ground truth (`worker/bakeoff/corpus.py`).
  - Kinds: invoices (single and multi-page line items), contracts with running headers and numbered clauses, and a non-English control.
  - Renderings: native 15, scanned 12, rotated 90/180/270 3, skewed ±7° 4, mixed native + table image 5, DOCX 5, phone photo with perspective and background 4, multi-page TIFF 2.
- **Shared preflight:** preflight runs once per document. Both parsers read the same normalized PDF and page facts, so the numbers compare parsers only.
- **Text metrics:** CER and WER (Levenshtein, whitespace-normalized) and bag-of-words F1, all over reading-order text with table cells included.
- **Table metrics:**
  - ICDAR-2013 adjacency-relation F1: each cell's right and down neighbour pairs, matched on normalized text.
  - Whether the table count is exact. Multi-page tables count as one after the merge.
- **Speed metrics:** seconds per page (mean and p95, first document excluded as warm-up), model init time, and peak RSS. Each parser runs in its own process.
- **Environment:** CPU only, Docker `--cpus 4 --memory 6g`, the M2 worker test image.
- **Versions:** docling 2.156.0 (TableFormer ACCURATE at the time; FAST since the follow-up below; Tesseract CLI OCR) and PyMuPDF 2.2 + Tesseract 5 with OpenCV ruled-grid tables. Both parsers use the same Tesseract, so the gap comes from layout and table structure, not OCR.
- **Reproduce:** `make bakeoff`. Report and raw per-document results: [evals/reports/m2-parser-bakeoff](../../evals/reports/m2-parser-bakeoff/REPORT.md).

## Results

| parser | CER % | WER % | BoW F1 % | table adj F1 % | table count exact % | s/page mean | s/page p95 | init s | peak RSS MB | errors |
|---|---|---|---|---|---|---|---|---|---|---|
| **docling** | **0.2** | **0.4** | **99.7** | **98.2** | **100** | 10.0 | 16.3 | 23.9 | 1545 | 0 |
| pymupdf-tesseract | 0.9 | 1.8 | 98.7 | 93.2 | 93.9 | **3.6** | **6.1** | **0.3** | **875** | 0 |

By variant (CER % / table adjacency F1 %):

| variant | n | docling | pymupdf-tesseract |
|---|---|---|---|
| native | 15 | 0.0 / 100 | 0.2 / 100 |
| scanned | 12 | 0.2 / 93.9 | 1.1 / 89.4 |
| rotated | 3 | 0.1 / 97.7 | 1.6 / 94.1 |
| skewed | 4 | 0.0 / – | 0.0 / – |
| mixed | 5 | 0.1 / 99.1 | 0.3 / 95.8 |
| docx | 5 | 1.0 / 100 | 1.0 / 100 |
| photo | 4 | 0.0 / 100 | 4.8 / 75.0 |
| tiff | 2 | 0.0 / – | 0.0 / – |

What the bake-off found on the way:
- **The first baseline run was not a fair comparison: 14.7% CER, 39% table F1.**
  - It OCRed scanned pages in one pass, and Tesseract read the table ruling lines as glyphs.
  - Adding raster ruled-table detection (`parse/raster_tables.py`: line morphology → grid → words to cells, lines erased before OCR) brought it to the numbers above.
  - Only the second run is reported as the result.
- **Docling adapter bugs, fixed before the reported run:**
  - FURNITURE-layer headers and footers were dropped.
  - List items lost their clause number (`ListItem.marker`).
  - Page-cell indexing was off by one, which dropped all spans and OCR confidences.
- **Language detection:** lingua's low-accuracy mode called a short English invoice Dutch with confidence 1.0. That is a terminal false reject. It now uses high-accuracy mode and makes no call below 100 letters (ADR-0018).

## Options
1. **Docling as the default.** Best on every quality metric, and clearly better where it matters most: scanned and photographed tables (photo table F1 100 vs 75; scanned CER 0.2 vs 1.1). It costs about 2.8× the CPU per page, 24 s of model load and about 1.5 GB RSS.
2. **pymupdf-tesseract as the default.** About 3× faster and lighter. It has no ML layout model and no borderless-table detection, which matters more on real documents than on this corpus. Most of its errors are on photos and table cells.
3. **Route per page:** baseline for native pages, Docling for scanned, photo and mixed pages. On native pages the two tie on accuracy (0.0 vs 0.2 CER, both 100 table F1) and the baseline is cheaper. But it means two layout models with different block granularity inside one document, and a second set of failure modes, for a saving only on native pages.

## Decision
**Docling is the default parser (`PP_PARSER=docling`).** pymupdf-tesseract stays as a supported, tested alternative: CI runs both through the same tool tests. Use it as the operator switch for low-memory hosts and as the comparison baseline in M3 evals. Per-page routing (option 3) is deferred: there is no quality case for it on this data, and the cost case is only native-page throughput, which is not a bottleneck for the demo.

## Failure modes
- **The synthetic corpus flatters both parsers.** Clean fonts, ruled tables and known vocabulary mean real scans will be worse; treat absolute numbers as an upper bound. The ranking is the result, not the levels.
- **Docling's CPU cost:**
  - About 10 s/page mean and 16 s p95 on the synthetic set. The parse timeout of 30 s/page (ADR-0018) leaves roughly 2× headroom over p95. Real FCC invoices are slower (see the follow-up).
  - A cold worker pays about 24 s of model load. The long-lived isolated child keeps models warm and recycles every 50 jobs.
- **Memory:** peak RSS is about 1.5 GB inside a 6 GB `RLIMIT_AS` and a 7 GB container limit. A pathological page can still hit the limit, which ends as `failed_limits`.
- **Upstream changes:** a Docling upgrade can change block segmentation (we already hit 0- vs 1-based `page_no`). The parser fingerprint goes into the parse idempotency key and the IR path, so an upgrade re-parses rather than mixing outputs. Pin the version and re-run `make bakeoff` on every upgrade.

## Mitigations
- Bake-off code, corpus generator and metrics are in the repo; `make bakeoff` re-runs the whole thing.
- Per-document results are committed next to the report, so regressions can be diffed per document.
- The Docling adapter is version-tolerant where we saw drift (page numbering, cell sources) and is covered by the same tool tests as the baseline.

## How we'll know it was wrong
- **M3 eval set (real public documents):** if Docling's text or table accuracy is within noise of the baseline, switch the default to pymupdf-tesseract for speed. If the baseline's borderless-table recall is much worse, that confirms this decision.
- **Production telemetry:** if p95 parse time passes about 20 s/page, or more than 1% of jobs end `failed_limits` (no SLOs are defined before M8; these are the working thresholds), revisit per-page routing (option 3) before buying hardware.

## Follow-up (2026-12-10): TableFormer FAST is the default

**Why.** The M3 holdout ingest of real FCC political-ad invoices (dense spot-listing tables) ran at 70–165 s/page with ACCURATE. More than half of the documents hit the 30 s/page parse timeout, which would have skewed the holdout toward easy documents. Profiling showed `table_structure` took about 95% of the parse time, for example 335 s of 341 s on one 2-page invoice. Giving Docling 5 threads instead of 2 did not help.

**What we measured.** Evidence: [table-mode-followup](../../evals/reports/m2-parser-bakeoff/table-mode-followup/).
- **Bake-off set, FAST:**
  - Same 50 documents, same environment.
  - Table adjacency F1 98.2 and CER 0.2: identical to ACCURATE on every document.
  - 7.7 s/page mean and 10.9 s p95, against 10.0 and 16.3.
  - The set cannot tell the modes apart: each document has one small ruled table.
- **20 real FCC invoices, both modes:** one invoice per station, 71 pages, 190 tables, CPU, `--cpus 4`.

| mode | s/page mean | doc s/page p95 | table-word recall vs PDF text layer | tables discarded |
|---|---|---|---|---|
| **fast** | **24.5** | **35** | **99.7%** | **0** |
| accurate | 68.5 | 131 | 97.2% | 3 |

- **Visual check of three pages** where the two modes gave grids of different shapes:
  - ACCURATE collapsed a scanned 42-row line-item table into 3 rows.
  - On two digital invoices, ACCURATE attached spot rows to the wrong order line and merged several spots' rates into one cell.
  - FAST kept every spot row on its own line. Its errors were small: two header cells merged, and noisy OCR text on the scan.
  - Word recall measures text capture only, not structure. The structure errors are what decided the switch.

**Decision.**
- `PP_DOCLING_TABLE_MODE` defaults to `fast`. `accurate` stays available as an operator switch.
- The table mode is part of the parser fingerprint (`docling:...:tables=fast`), so it is part of the parse idempotency key and the IR path. Changing the mode re-parses; it never mixes outputs.
- The IR's `parser.version` says the mode (`docling 2.156.0 / adapter 2 / tables fast`), so bake-off reports and IR show which mode produced them. The committed bake-off report above predates this label and is ACCURATE; re-running `make bakeoff` now measures FAST.
- An invalid `PP_DOCLING_TABLE_MODE` stops the worker at startup.

**Still open.**
- FCC invoices still parse at about 25 s/page. That is above the 20 s/page working threshold in "How we'll know it was wrong" and close to the 30 s/page timeout.
- Per-page routing (option 3) and the timeout budget are to be revisited with the M3 eval numbers.
