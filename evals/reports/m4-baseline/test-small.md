# Eval 20261212T173009Z-rules-baseline-test-small

- Split `test/small`, 50 documents of at most 10 pages, commit `6710402f3f` plus uncommitted changes
- extractor: `rules-baseline`, rules: `rules.v2`, schema: `v1`, parser: `docling:docling=2.156.0:adapter=2:tables=fast`, metrics: `2`, doc_type: `from the label (classify is built in M5)`
- All values in percent. F1 counts a field as right after normalization. Hallucination rate: share of fields absent from the document that got a value.

## Overall and by slice

|  | docs | P | R | F1 | halluc. | ANLS | row F1 | cell F1 |
|---|--:|--:|--:|--:|--:|--:|--:|--:|
| **all** | 50 | 77.0 | 55.2 | 64.3 | 9.5 | 42.5 | 57.5 | 76.9 |
| doc_type: contract | 12 | 73.5 | 71.4 | 72.5 | 57.1 | 83.3 | – | – |
| doc_type: invoice | 22 | 79.5 | 55.8 | 65.6 | 4.4 | 41.7 | 66.2 | 83.9 |
| doc_type: receipt | 16 | 69.2 | 40.0 | 50.7 | 0.0 | 30.8 | 7.1 | 16.7 |
| source: cord | 8 | 100.0 | 7.7 | 14.3 | 0.0 | – | 7.1 | 16.7 |
| source: cuad | 6 | 80.0 | 80.0 | 80.0 | 50.0 | 83.3 | – | – |
| source: deepform | 8 | 78.6 | 68.8 | 73.3 | – | 77.8 | – | – |
| source: kleister_nda | 6 | 70.8 | 68.0 | 69.4 | 60.0 | – | – | – |
| source: sroie | 8 | 68.0 | 53.1 | 59.7 | – | 30.8 | – | – |
| source: synthetic | 14 | 79.7 | 54.5 | 64.8 | 4.4 | 37.0 | 66.2 | 83.9 |
| page_kind: mixed | 1 | 50.0 | 50.0 | 50.0 | – | 68.2 | – | – |
| page_kind: native | 23 | 81.1 | 68.8 | 74.5 | 16.7 | 57.3 | 78.4 | 96.5 |
| page_kind: scanned | 26 | 72.2 | 42.5 | 53.5 | 3.0 | 29.7 | 32.6 | 51.0 |
| degraded: no | 7 | 84.9 | 68.3 | 75.7 | 4.3 | 50.6 | 78.4 | 96.5 |
| degraded: yes | 7 | 72.3 | 41.0 | 52.3 | 4.5 | 22.9 | 44.8 | 62.0 |

## By field

| field | labelled | P | R | F1 | absent | halluc. |
|---|--:|--:|--:|--:|--:|--:|
| amount_due | 1 | – | 0.0 | 0.0 | 13 | 0.0 |
| currency | 14 | 100.0 | 85.7 | 92.3 | 0 | – |
| customer_address | 14 | 100.0 | 35.7 | 52.6 | 0 | – |
| customer_name | 22 | 75.0 | 40.9 | 52.9 | 0 | – |
| date | 8 | 85.7 | 75.0 | 80.0 | 0 | – |
| due_date | 10 | 100.0 | 80.0 | 88.9 | 4 | 0.0 |
| effective_date | 5 | 66.7 | 80.0 | 72.7 | 1 | 100.0 |
| governing_law | 10 | 88.9 | 80.0 | 84.2 | 2 | 50.0 |
| invoice_date | 14 | 90.0 | 64.3 | 75.0 | 0 | – |
| invoice_number | 10 | 100.0 | 60.0 | 75.0 | 4 | 0.0 |
| merchant_address | 8 | 66.7 | 25.0 | 36.4 | 0 | – |
| merchant_name | 8 | 37.5 | 37.5 | 37.5 | 0 | – |
| parties | 6 | 66.7 | 50.0 | 57.1 | 0 | – |
| payment_terms | 5 | 100.0 | 60.0 | 75.0 | 9 | 0.0 |
| po_number | 7 | 100.0 | 28.6 | 44.4 | 7 | 0.0 |
| subtotal | 19 | 100.0 | 47.4 | 64.3 | 3 | 0.0 |
| tax_total | 11 | 62.5 | 45.5 | 52.6 | 11 | 0.0 |
| term | 2 | 50.0 | 100.0 | 66.7 | 4 | 50.0 |
| title | 6 | 83.3 | 83.3 | 83.3 | 0 | – |
| total_amount | 37 | 96.2 | 67.6 | 79.4 | 1 | 0.0 |
| vendor_address | 14 | 27.3 | 21.4 | 24.0 | 0 | – |
| vendor_name | 14 | 42.9 | 42.9 | 42.9 | 0 | – |
| vendor_tax_id | 10 | 66.7 | 60.0 | 63.2 | 4 | 50.0 |

## Operations

- Parse, native: p50 5.67 s, p95 28.011 s per page (23 documents)
- Parse, scanned: p50 7.93 s, p95 41.48 s per page (26 documents)
- Extract: p50 0.003 s, p95 0.021 s per document
- Failures: 0 parse, 0 extract
- LLM cost: $0.0000
