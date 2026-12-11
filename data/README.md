# paperProof evaluation data (`ppdata`)

Tooling for M3 (ADR-0020, EVAL_PLAN.md): public datasets, a synthetic generator with known
ground truth, fixed splits, and the real holdout (scrapers, pre-labeling, owner
verification). Everything generated is gitignored; code, manifests and docs are committed.

```
data/
  ppdata/            package (CLI: `ppdata`)
  scripts/           one downloader per dataset (thin wrappers over `ppdata download/convert`)
  manifests/         downloads.v1.json (pinned checksums), splits.v1.json (fixed splits)
  raw/               downloaded datasets                      (gitignored)
  cases/             unified eval cases, one JSONL per source (gitignored)
  synthetic/out/     generated PDFs + ground truth            (gitignored)
  real_holdout/      README + manifests committed; files/, ir/, labels/ gitignored
  LICENSES.md        per-dataset license and terms
```

## Setup

```powershell
cd data; uv sync
```

The synthetic generator needs WeasyPrint (pango), which does not run on Windows; use the
data image there:

```powershell
docker build -f deploy/Dockerfile.data --build-context schemas=schemas -t paperproof-data data
```

## Public datasets

```powershell
uv run ppdata download all      # FUNSD, CORD v2, SROIE, CUAD, Kleister-NDA, Deepform 2020 (~3 GB)
uv run ppdata convert all       # -> cases/<source>.jsonl
```

Downloads go through the polite client (robots.txt per RFC 9309, throttling, retries) and
stop if less than 5 GB of disk would remain. The first download pins each artifact's
SHA-256 in `manifests/downloads.v1.json`; later downloads must match. DocILE needs
registration and is not automated.

## Synthetic documents

```powershell
docker run --rm -v "${PWD}/data:/data" paperproof-data synth --n-per-layout 30
```

There are 17 layouts: 12 invoice and 5 purchase-order or claim-form layouts (`ppdata/synth/layouts/`). Documents
vary in locale (US, UK, IE, DE, FR, NL, ES, CA, AU), currency and number format, date format, tax
scheme (none, single or mixed VAT/GST/sales tax), credit notes, partial payments, missing optional
fields and multi-page line items. Half of them get scan degradation (rotation, shear, blur, noise,
salt and pepper, JPEG, low DPI, stamps, folds, shadows, fax binarization). The exact parameters
are stored in each case's `meta.degradation`, and a (layout, seed) pair always produces the same
bytes. Ground truth contains only what the layout prints: a layout without a unit-price column
has no `unit_price`.

Layouts `inv_j_two_column`, `inv_k_ledger`, `inv_l_minimal_mono` and `po_e_claim_dental` appear
only in `test_unseen_layout`.

## Case format and splits

The case format is defined in `schemas/eval/eval_case.v1.json`. It is validated on every write.

```powershell
uv run ppdata splits build   # assign new docs, keep every existing assignment
uv run ppdata splits check   # CI: nothing moved vs the committed manifest
```

Assignment rules are in order:

1. Holdout sources go to `real_holdout`.
2. Held-out layouts go to `test_unseen_layout`.
3. The dataset's official test split goes to `test`, and its train/validation splits go to `dev`.
4. Everything else is split 80/20 into dev/test by a stable hash of the group key (station, collection or contract), so a group never straddles splits.

## Real holdout

See [real_holdout/README.md](real_holdout/README.md) for sources, sampling and labeling.

```powershell
uv run ppdata holdout scrape                    # FCC + UCSF candidates (1 req/s, cached, resumable)
uv run ppdata holdout sample                    # dedupe + stratified sample -> real_holdout/manifest.json
uv run ppdata holdout ingest --only-sampled     # upload through the API (PP_HOLDOUT_API_KEY), store IR
uv run ppdata holdout sample                    # re-sample with IR: near-dup removal, scan detection
uv run ppdata holdout prelabel                  # Gemini pre-labels + auto-verify (needs GEMINI_API_KEY)
uv run ppdata holdout label                     # owner verification tool on http://127.0.0.1:8765
uv run ppdata holdout cases                     # verified labels -> cases/*_holdout.jsonl + correction report
```
