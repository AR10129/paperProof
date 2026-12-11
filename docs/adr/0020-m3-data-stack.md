# ADR-0020: M3 data stack — datasets, synthetic generator, scrapers, pre-labeling

- Status: proposed
- Date: 2026-12-07

## Context
M3 builds the evaluation data (spec §5, EVAL_PLAN.md): public labeled datasets converted to
one case format, a synthetic generator with known ground truth, fixed splits, and a small
real holdout scraped from public records with pre-labels the owner verifies. Owner choices
at the M3 kickoff: labeled sets + a small scrape (~300 candidates, 1 request/s), **no EDGAR
for now**, Gemini as the pre-labeler (wired, run only once a key is in `.env`).

Disk is tight (C: ~24 GB free), raw data must never be committed, and the development
machine is Windows (no GTK/pango, so WeasyPrint does not run natively).

## Options
1. **Package location**: (a) `data/` as its own uv project (`ppdata`), (b) inside the worker
   package.
2. **HTML→PDF**: (a) WeasyPrint in a Linux container, (b) PyMuPDF `Story` (pure wheel,
   CSS subset), (c) Playwright/Chromium.
3. **Degradation**: (a) Augraphy, (b) own OpenCV pipeline with explicit parameters.
4. **Holdout IR for auto-verification**: (a) upload through the API into a dedicated
   tenant and read the stored IR, (b) call the parser in-process.
5. **Labeling tool**: (a) small local server + static page now, folded into the review UI's
   labeling mode later (M7), (b) wait for the review UI.

## Failure modes
- 1b couples eval tooling to the worker's dependency set and image; 1a duplicates a few deps.
- 2b: limited CSS (no flex/grid) narrows layout variety; 2c is ~300 MB of browser.
  2a: works only in a container on Windows, so local generator runs need Docker.
- 3a: last release is old and pulls numba/scikit-learn; parameters of its random
  augmentations are not all exposed for storage. 3b: we own realism.
- 4b skips the upload safety checks the spec requires for untrusted scraped files.
- 5b blocks the owner's verification pass for several milestones.

## Decision
- **`data/` is its own uv project, package `ppdata`**, CLI `ppdata` (subcommands
  `download`, `convert`, `synth`, `splits`, `scrape`, `sample`, `prelabel`, `verify`,
  `label`). Python 3.12, ruff + mypy strict, pytest. Generated/downloaded content lives in
  gitignored `data/raw/`, `data/cache/`, `data/cases/`, `data/synthetic/out/`,
  `data/real_holdout/files/`; committed: code, `data/manifests/*.json` (download checksums,
  splits), `data/LICENSES.md`, `data/real_holdout/README.md` and its manifest.
- **Renderer: WeasyPrint in `deploy/Dockerfile.data`** (Debian + pango). CI runs on Linux
  natively. Fonts installed in the image (DejaVu, Liberation, Noto) so layouts vary in font.
- **Degradation: own OpenCV pipeline (3b)** — rotation, skew, blur, Gaussian/salt noise,
  JPEG quality, low DPI resample, stamps, fold lines, shadow gradients. Every sample stores
  the exact parameter dict and seed; same seed ⇒ same bytes. Augraphy dropped: reproducible
  stored parameters matter more than its extra effects. Supersedes that line of ADR-0015.
- **Unified case format**: JSON Schema `schemas/eval/eval_case.v1.json` + a pydantic model
  in `ppdata.cases`; cases are JSONL per source in `data/cases/`. Ground-truth keys per
  doc type are fixed in the schema's `$defs` (invoice, receipt, contract, form); amounts
  are `{amount: "<decimal string>", currency}`; dates ISO-8601; absent fields are omitted
  (absence is ground truth for the hallucination metric).
- **Splits**: `data/manifests/splits.v1.json` maps `doc_id → {split, sha256, group}`.
  Official dataset splits are kept (official test → `test`, train/val → `dev`); otherwise a
  stable hash of the group key (layout, contract, station) assigns 80/20 dev/test. Synthetic:
  3 of 12 invoice layouts and 1 of 5 PO/claim layouts are `test_unseen_layout` only. Once a
  `doc_id` is in the manifest its split never changes (`ppdata splits check` enforces this);
  new docs are appended.
- **Datasets** (downloaders verify SHA-256 against `data/manifests/downloads.v1.json`):
  FUNSD (zip), CORD v2 and SROIE (Hugging Face parquet), CUAD (Zenodo, md5 published),
  Kleister-NDA (git sparse clone of train + dev-0 and their PDFs), Deepform 2020 labeled
  manifest (1,000 docs, PDFs from the project's public S3 sample). RVL-CDIP skipped (size).
  DocILE needs registration: `ppdata download docile --token` stub, documented only.
- **Scrapers** share `ppdata.http.PoliteClient`: honest, generic User-Agent
  (`research-doc-fetcher/<v> (automated; ...)`; it names no person or project, and contact
  details are sent only if the operator sets `PP_SCRAPER_CONTACT`),
  robots.txt check, ≥1 s between requests per host, on-disk cache keyed by URL hash,
  backoff with `Retry-After` on 429/5xx, resume from cache + state file.
  - **FCC** (`publicfiles.fcc.gov` documented JSON API): stations sampled across TV/FM/AM,
    Political Files folders for 2025–2026, files whose names indicate invoice / order /
    contract, ≤2 files per station. Stations in Deepform's labeled manifest are excluded
    (source-level separation).
  - **UCSF IDL** (Solr `metadata.idl.ucsf.edu`, PDFs from the AWS Open Data bucket
    `ucsf-idl-dataset`): types invoice / contract / agreement, ≤8 pages, **non-tobacco
    industries only** — FUNSD/RVL-CDIP derive from the tobacco collections, so excluding
    them gives collection-level separation. ≤3 docs per collection.
  - Per file manifest: URL, retrieval time, SHA-256, source metadata, publication date,
    terms URL. Dedupe: SHA-256, then MinHash (datasketch, 128 perms, Jaccard ≥ 0.8) on
    extracted text. Stratified sample: target 60 invoices / 60 contracts / 30 messy scans
    with per-source caps, recorded in the README. Without EDGAR, contracts come from FCC
    contracts/orders and UCSF agreements; the README states this gap.
- **Holdout IR via the API (4a)**: `ppdata holdout ingest` uploads each file into a
  `holdout` tenant through the public upload endpoint and stores the resulting IR next to
  the file, so scraped PDFs pass the same safety checks as user uploads.
- **Pre-labeler**: `ppdata.prelabel.Labeler` protocol; `GeminiLabeler` (google-genai SDK,
  JSON-schema structured output, default model **`gemini-4-carbon`**, overridable by
  `PP_PRELABEL_MODEL`, key `GEMINI_API_KEY`), `FakeLabeler` for tests. Responses cached by
  request hash; model id + version recorded in each label. Non-Anthropic per ADR-0007.
- **Auto-verify**: each field's evidence quote must fuzzy-match the IR text (rapidfuzz
  partial ratio ≥ 90) on the cited page; invoice arithmetic (Σ lines ≈ subtotal, subtotal +
  tax ≈ total, ±0.01); dates parse; failures and labeler disagreements ⇒ `disputed`.
- **Labeling tool (5a)**: `ppdata label serve` — stdlib HTTP server on 127.0.0.1 with a
  static page: page image, evidence box overlay, keyboard accept (`a`) / edit (`e`) /
  not-present (`n`) / next (`j`), disputed fields first; writes `verified_by`,
  `verified_at` and the correction flag to the label file.

## Mitigations
- Downloads print size before fetching and stop if free disk < 5 GB.
- Scraped files are never opened in dev tooling except through `ingest` and `label`.
- `ppdata splits check` runs in CI; any moved doc fails the build.

## How we'll know it was wrong
Synthetic F1 > 15 pts above real-dataset F1 at M4 (generator too easy); FCC/UCSF scrape
yields < 150 usable docs after dedupe; owner verification averages > 3 min/doc.
