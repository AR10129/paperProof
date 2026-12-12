# Eval 20261212T173000Z-rules-baseline-dev-small

- Split `dev/small`, 50 documents of at most 10 pages, commit `6710402f3f` plus uncommitted changes
- extractor: `rules-baseline`, rules: `rules.v2`, schema: `v1`, parser: `docling:docling=2.156.0:adapter=2:tables=fast`, metrics: `2`, doc_type: `from the label (classify is built in M5)`
- All values in percent. F1 counts a field as right after normalization. Hallucination rate: share of fields absent from the document that got a value.

## Overall and by slice

|  | docs | P | R | F1 | halluc. | ANLS | row F1 | cell F1 |
|---|--:|--:|--:|--:|--:|--:|--:|--:|
| **all** | 50 | 77.5 | 55.4 | 64.6 | 7.1 | 46.2 | 68.9 | 87.8 |
| doc_type: contract | 12 | 80.0 | 70.6 | 75.0 | 28.6 | 78.1 | – | – |
| doc_type: invoice | 22 | 80.2 | 58.0 | 67.3 | 5.3 | 45.5 | 73.5 | 90.2 |
| doc_type: receipt | 16 | 60.0 | 33.3 | 42.9 | 0.0 | 37.6 | 14.3 | 46.8 |
| source: cord | 8 | 100.0 | 7.7 | 14.3 | 0.0 | – | 14.3 | 46.8 |
| source: cuad | 6 | 72.7 | 72.7 | 72.7 | 0.0 | 78.1 | – | – |
| source: deepform | 8 | 80.0 | 75.0 | 77.4 | – | 92.2 | – | – |
| source: kleister_nda | 6 | 84.2 | 69.6 | 76.2 | 33.3 | – | – | – |
| source: sroie | 8 | 58.3 | 43.8 | 50.0 | – | 37.6 | – | – |
| source: synthetic | 14 | 80.2 | 56.4 | 66.2 | 5.3 | 39.6 | 73.5 | 90.2 |
| page_kind: mixed | 1 | 50.0 | 50.0 | 50.0 | – | 82.6 | – | – |
| page_kind: native | 23 | 82.8 | 74.6 | 78.5 | 11.1 | 66.4 | 100.0 | 100.0 |
| page_kind: scanned | 26 | 72.2 | 41.9 | 53.1 | 5.3 | 33.4 | 49.1 | 79.5 |
| degraded: no | 5 | 84.5 | 76.6 | 80.3 | 0.0 | 56.5 | 100.0 | 100.0 |
| degraded: yes | 9 | 76.2 | 44.4 | 56.1 | 7.4 | 30.1 | 54.2 | 82.9 |

## By field

| field | labelled | P | R | F1 | absent | halluc. |
|---|--:|--:|--:|--:|--:|--:|
| amount_due | 1 | 100.0 | 100.0 | 100.0 | 13 | 0.0 |
| currency | 14 | 100.0 | 71.4 | 83.3 | 0 | – |
| customer_address | 14 | 83.3 | 35.7 | 50.0 | 0 | – |
| customer_name | 22 | 85.7 | 54.5 | 66.7 | 0 | – |
| date | 8 | 83.3 | 62.5 | 71.4 | 0 | – |
| due_date | 12 | 100.0 | 83.3 | 90.9 | 2 | 0.0 |
| effective_date | 3 | 100.0 | 66.7 | 80.0 | 3 | 0.0 |
| governing_law | 11 | 90.9 | 90.9 | 90.9 | 1 | 0.0 |
| invoice_date | 14 | 100.0 | 71.4 | 83.3 | 0 | – |
| invoice_number | 11 | 100.0 | 54.5 | 70.6 | 3 | 0.0 |
| merchant_address | 8 | 50.0 | 25.0 | 33.3 | 0 | – |
| merchant_name | 8 | 37.5 | 37.5 | 37.5 | 0 | – |
| parties | 6 | 100.0 | 54.5 | 70.6 | 0 | – |
| payment_terms | 8 | 100.0 | 50.0 | 66.7 | 6 | 0.0 |
| po_number | 5 | – | 0.0 | 0.0 | 9 | 0.0 |
| subtotal | 17 | 100.0 | 58.8 | 74.1 | 5 | 0.0 |
| tax_total | 15 | 84.6 | 73.3 | 78.6 | 7 | 14.3 |
| term | 3 | 40.0 | 66.7 | 50.0 | 3 | 66.7 |
| title | 6 | 66.7 | 66.7 | 66.7 | 0 | – |
| total_amount | 38 | 83.3 | 52.6 | 64.5 | 0 | – |
| vendor_address | 14 | 8.3 | 7.1 | 7.7 | 0 | – |
| vendor_name | 14 | 46.2 | 42.9 | 44.4 | 0 | – |
| vendor_tax_id | 10 | 80.0 | 80.0 | 80.0 | 4 | 25.0 |

## Operations

- Parse, native: p50 7.297 s, p95 70.055 s per page (23 documents)
- Parse, scanned: p50 13.6 s, p95 46.657 s per page (26 documents)
- Extract: p50 0.003 s, p95 0.028 s per document
- Failures: 0 parse, 0 extract
- LLM cost: $0.0000
