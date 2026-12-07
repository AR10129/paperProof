# M2 parser bake-off

50 synthetic documents with exact ground truth (worker/bakeoff/corpus.py); shared preflight.
CER/WER: % edit distance (lower is better). BoW F1, table adjacency F1: % (higher is better).

| parser | CER | WER | BoW F1 | table adj F1 | table count exact | s/page mean | s/page p95 | init s | peak RSS MB | errors |
|---|---|---|---|---|---|---|---|---|---|---|
| docling | 0.2 | 0.4 | 99.7 | 98.2 | 100.0 | 10.024 | 16.254 | 23.88 | 1545 | 0 |
| pymupdf-tesseract | 0.9 | 1.8 | 98.7 | 93.2 | 93.9 | 3.563 | 6.102 | 0.3 | 875 | 0 |

## By variant (CER % / table adjacency F1 %)

| variant | n | docling | pymupdf-tesseract |
|---|---|---|---|
| native | 15 | 0.0 / 100.0 | 0.2 / 100.0 |
| scanned | 12 | 0.2 / 93.9 | 1.1 / 89.4 |
| rotated | 3 | 0.1 / 97.7 | 1.6 / 94.1 |
| skewed | 4 | 0.0 / - | 0.0 / - |
| mixed | 5 | 0.1 / 99.1 | 0.3 / 95.8 |
| docx | 5 | 1.0 / 100.0 | 1.0 / 100.0 |
| photo | 4 | 0.0 / 100.0 | 4.8 / 75.0 |
| tiff | 2 | 0.0 / - | 0.0 / - |

Versions: docling = docling 2.156.0 / adapter 2; pymupdf-tesseract = pymupdf 2.2 / adapter 2
