# ADR-0005: Parsing stack

- Status: accepted · Date: 2026-12-06 · Docling confirmed as the default by the M2 bake-off ([ADR-0019](0019-m2-parser-bakeoff.md), 2026-12-07)

## Context
We must turn native PDFs, scans, photos and DOCX into a layout-aware IR with bboxes, tables and OCR confidence, swappable without touching extraction.

## Options
| Concern | Options |
|---|---|
| Native text | **PyMuPDF**; pdfplumber |
| Layout + tables + OCR | **Docling**; PaddleOCR (PP-Structure); Tesseract + custom layout; cloud (Textract / Azure DI) as optional backend |
| OCR engine | Tesseract 5; EasyOCR; RapidOCR (via Docling) |
| DOCX → PDF | **LibreOffice headless**; python-docx direct |
| PDF check/repair | **qpdf** CLI; pikepdf |
| Language ID | **lingua-py**; fastText lid.176 |

## Failure modes
- PyMuPDF: AGPL license — fine for self-hosted OSS use, a problem for closed redistribution. pdfplumber: slower, weaker on malformed files.
- Docling: heavy models (CPU latency per scanned page), fast-moving API, table accuracy on dense invoices unproven. PaddleOCR: heavy deps, sparse English docs. Tesseract-only: weak layout/tables. Cloud: data leaves the box, per-page cost.
- LibreOffice: slow cold start, fidelity issues on complex DOCX, a large attack surface (sandboxed). python-docx: no page geometry → no bboxes, breaks the uniform pipeline.
- qpdf: cannot repair everything; pikepdf is qpdf underneath anyway (Python binding).

## Decision
PyMuPDF for native text; Docling for layout/tables/OCR (confirmed in ADR-0019; pymupdf-tesseract kept as the alternative); LibreOffice headless for DOCX; qpdf CLI for check/repair; lingua for language ID. Parser output is normalized into our IR; Docling-specific structures never leak downstream.

## Mitigations
`Parser` interface with ≥2 implementations by M2 (Docling, Tesseract+PyMuPDF heuristic layout); bake-off on 50 mixed docs measuring CER/WER, table cell F1, seconds/page; LibreOffice runs with a throwaway profile dir and timeout; AGPL noted in `LICENSES` for the project (we publish source).

## How we'll know it was wrong
Bake-off: alternative beats Docling by >3 pts table F1 or >30% speed at equal accuracy; or parse-stage share of error-analysis failures > 30%.
