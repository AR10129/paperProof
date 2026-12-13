# Eval 20261212T220852Z-pipeline-dev-ci

- Split `dev/ci`, 50 documents of at most 10 pages, commit `25c96baafd` plus uncommitted changes
- extractor: `pipeline`, rules: `rules.v3`, schema: `v1`, validate: `validate.v1`, parser: `docling:docling=2.156.0:adapter=3:tables=fast`, metrics: `2`, doc_type: `from the label; the classifier is scored by `ppeval classifier``
- All values in percent. F1 counts a field as right after normalization. Hallucination rate: share of fields absent from the document that got a value.

## Overall and by slice

|  | docs | P | R | F1 | halluc. | ANLS | row F1 | cell F1 |
|---|--:|--:|--:|--:|--:|--:|--:|--:|
| **all** | 50 | 96.8 | 90.8 | 93.7 | 0.8 | 90.5 | 86.9 | 90.4 |
| doc_type: contract | 10 | 77.8 | 73.7 | 75.7 | 0.0 | 73.7 | – | – |
| doc_type: invoice | 40 | 97.6 | 91.5 | 94.4 | 0.9 | 91.4 | 86.9 | 90.4 |
| source: cuad | 10 | 77.8 | 73.7 | 75.7 | 0.0 | 73.7 | – | – |
| source: synthetic | 40 | 97.6 | 91.5 | 94.4 | 0.9 | 91.4 | 86.9 | 90.4 |
| page_kind: native | 26 | 98.1 | 97.2 | 97.7 | 0.0 | 96.8 | 97.7 | 99.6 |
| page_kind: scanned | 24 | 95.7 | 86.0 | 90.6 | 1.4 | 85.8 | 76.5 | 81.4 |
| degraded: no | 16 | 100.0 | 99.5 | 99.7 | 0.0 | 99.9 | 97.7 | 99.6 |
| degraded: yes | 24 | 95.7 | 86.0 | 90.6 | 1.4 | 85.8 | 76.5 | 81.4 |

## By field

| field | labelled | P | R | F1 | absent | halluc. |
|---|--:|--:|--:|--:|--:|--:|
| amount_due | 2 | 100.0 | 100.0 | 100.0 | 38 | 0.0 |
| currency | 40 | 100.0 | 95.0 | 97.4 | 0 | – |
| customer_address | 40 | 100.0 | 92.5 | 96.1 | 0 | – |
| customer_name | 40 | 100.0 | 92.5 | 96.1 | 0 | – |
| due_date | 32 | 100.0 | 90.6 | 95.1 | 8 | 0.0 |
| governing_law | 9 | 88.9 | 88.9 | 88.9 | 1 | 0.0 |
| invoice_date | 40 | 100.0 | 92.5 | 96.1 | 0 | – |
| invoice_number | 31 | 100.0 | 87.1 | 93.1 | 9 | 0.0 |
| payment_terms | 23 | 86.4 | 82.6 | 84.4 | 17 | 0.0 |
| po_number | 13 | 100.0 | 100.0 | 100.0 | 27 | 0.0 |
| subtotal | 40 | 100.0 | 92.5 | 96.1 | 0 | – |
| tax_total | 31 | 96.7 | 93.5 | 95.1 | 9 | 0.0 |
| title | 10 | 66.7 | 60.0 | 63.2 | 0 | – |
| total_amount | 40 | 100.0 | 95.0 | 97.4 | 0 | – |
| vendor_address | 40 | 92.1 | 87.5 | 89.7 | 0 | – |
| vendor_name | 40 | 92.5 | 92.5 | 92.5 | 0 | – |
| vendor_tax_id | 30 | 96.3 | 86.7 | 91.2 | 10 | 10.0 |

## Operations

- Parse, native: p50 6.5 s, p95 23.703 s per page (26 documents)
- Parse, scanned: p50 15.148 s, p95 23.505 s per page (24 documents)
- Extract: p50 0.009 s, p95 0.025 s per document
- Failures: 0 parse, 0 extract
- LLM cost: $0.0000
