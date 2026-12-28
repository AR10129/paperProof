# Real holdout

About 150 real, legally public documents that the system is never developed on. They are only
run for milestone reports and the final report (spec §5.3, EVAL_PLAN.md §2). Only this README and
the manifests are committed. `files/`, `ir/` and `labels/` stay local, because the documents may
contain personal data and UCSF documents may be copyrighted by their creators.

**Do not open these files during prompt iteration or error analysis.**

**Used so far:** 24 FCC documents were pre-labelled (`gemini-4-hydrogen`), 23 invoices checked by the owner and scored, one
is not an invoice. The results are in [the final report](../../evals/reports/m10-final/README.md#the-two-holdout-exams).
Those 23 are used up; the others are still unseen.

## Sources

| Source | What | Access | Separation from dev/test |
|---|---|---|---|
| FCC Public Inspection Files | Political-file invoices, orders, contracts and NAB forms of TV, FM and AM stations, 2025–2026 | publicfiles.fcc.gov documented JSON API | Every station in Deepform's labeled data is excluded, matched on base callsign. Deepform is the only FCC data in dev/test. |
| UCSF Industry Documents Library | Scanned invoices, purchase orders, contracts and agreements, ≤ 8–12 pages | Solr index `metadata.idl.ucsf.edu`, PDFs from the AWS Open Data bucket `ucsf-idl-dataset` | **Non-tobacco industries only.** FUNSD and RVL-CDIP come from the tobacco collections, so no UCSF collection here overlaps dev/test. |

SEC EDGAR is not used yet (owner decision, 2026-12-07). Contracts come from FCC orders and
contracts and from UCSF agreements, so the contract mix is narrower than the spec intends.
Adding EDGAR EX-10 exhibits later would fix this.

Scraping rules: the honest generic User-Agent `research-doc-fetcher/<v>`, robots.txt applied
per RFC 9309, at most 1 request per second per host (0.5 s for the S3 file buckets), backoff
on 429/5xx that honours `Retry-After`, and every response cached so a stopped crawl resumes.
`manifest.candidates.json` records per file: URL, retrieval time, SHA-256, size, source
metadata (station or collection, file name, folder), publication date and terms.

## Pipeline

1. `ppdata holdout scrape` collects about 300 candidates: FCC (≤ 2 per station, invoices
   preferred, contracts capped at 45%) and UCSF (≤ 3 per collection).
2. `ppdata holdout ingest` uploads each file through the public API into a dedicated `holdout`
   tenant. Scraped PDFs are untrusted, so they get the same MIME/limit checks and sandboxed
   parsing as user uploads. The returned IR is stored in `ir/`.
3. `ppdata holdout sample` removes exact duplicates (SHA-256) and near-duplicates (MinHash,
   128 permutations, Jaccard ≥ 0.8 on digit-masked 5-word shingles of the IR text). It then
   draws a stratified sample: 60 invoices, 60 contracts and 30 extra-messy scans (UCSF documents
   whose pages are mostly scanned), plus a 30% reserve. The draw round-robins over stations and
   collections, newest first, so no station or vendor template dominates. The result goes to
   `manifest.json`, including its composition.
4. `ppdata holdout prelabel` runs the Gemini pre-labeler: a different model family from the
   pipeline's (ADR-0007), JSON-schema output, an evidence quote and page number per field, the
   model version recorded, and responses cached. `--only FILE` limits it to chosen documents.
5. Auto-verify checks four things: the quote must match the IR text of the cited page
   (OCR-tolerant, ≥ 90), the value must appear in its quote, dates must parse, and invoice
   arithmetic must hold (±0.01). It also compares against an optional second labeler. Any
   failure makes the field `disputed`.
6. `ppdata holdout label` opens the owner verification tool at http://127.0.0.1:8765. It shows
   the page image with the evidence highlighted and the disputed fields first. Keys: `a` accept,
   `e` edit, `n` not present, `+` add a missing field, `u` unusable. It records `verified_by` and
   `verified_at`. The target is 1–2 minutes per document.
7. `ppdata holdout cases` writes `cases/fcc_holdout.jsonl` and `cases/ucsf_holdout.jsonl`
   (split `real_holdout`, `gt_quality: verified`). **Only verified labels count.** It also
   reports how often the owner corrected or removed a pre-label.

Results are reported separately for recent and older documents, using the publication dates in
the manifest. FCC documents are from 2025–2026, after the LLMs' knowledge cutoffs; UCSF
documents are decades old.

## Privacy

These are public records, but they contain names, phone numbers, emails and signatures. Run
Presidio and redact properly (burn into the image, drop the text layer, verify nothing can be
extracted) before any holdout document appears in the demo, screenshots or video.

## Composition

From `manifest.json` (seed 20261207, drawn 2026-12-11 with `ppdata holdout sample --fresh`).

| | count |
|---|---|
| Candidates scraped and ingested | 269 |
| Dropped: did not parse | 1 |
| Dropped: exact duplicates | 0 |
| Dropped: near-duplicates | 7 |
| **Selected** | **150**: 60 invoices, 60 contracts, 30 extra-messy scans |
| Reserve | 42: 18 invoices, 15 contracts, 9 messy scans (target 30%, got 28%) |
| Shortfall against targets | none |

- **By source:** FCC 119, UCSF 31, from 126 distinct stations and collections.
- **By date:** 119 from 2025–2026 (after the LLM cutoffs), 25 older (UCSF, 2005–2017), 6 undated. Recent and older are reported separately.
- **Native vs scanned:** 82 native, 68 scanned.
- **Pages:** 1 page 27, 2–3 pages 71, 4–8 pages 42, 9+ pages 10.

### How the IR was produced

The holdout IR comes from the real pipeline (public API → preflight → parse), with these settings:

- Docling 2.156.0, adapter 2, **TableFormer FAST** (`PP_DOCLING_TABLE_MODE=fast`, fingerprint `docling:docling=2.156.0:adapter=2:tables=fast`; see the ADR-0019 follow-up). Tesseract 5.5 CLI OCR.
- Parse timeout 120 s + **90 s/page** (the committed default is 30 s/page). Real FCC invoices parse at about 25 s/page, so 30 s/page would have dropped many dense spot listings and skewed the holdout toward easy documents.
- Worker: 5 CPUs, 3.5 GB memory limit, 6 GiB child address-space cap. The run started with 2 workers and finished on 1, because the 8 GB host could not hold two.
- One candidate did not parse: `ucsf_qzhw0229`, a 4-page scan whose pages declare about 3000×5000 pt (42×69 in). Docling ran out of memory rendering it. It is recorded as an unexpected stage failure, but it is really a resource limit (open finding for M3 review: classify allocation failures as `failed_limits`, and rescale absurd page sizes in preflight).
- An earlier run with TableFormer ACCURATE was discarded. Every document was re-parsed with FAST, so the whole holdout comes from one parser configuration.
