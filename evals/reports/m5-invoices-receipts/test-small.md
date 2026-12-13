# Eval 20261212T220856Z-pipeline-test-small

- Split `test/small`, 50 documents of at most 10 pages, commit `25c96baafd` plus uncommitted changes
- extractor: `pipeline`, rules: `rules.v3`, schema: `v1`, validate: `validate.v1`, parser: `docling:docling=2.156.0:adapter=3:tables=fast`, metrics: `2`, doc_type: `from the label; the classifier is scored by `ppeval classifier``
- All values in percent. F1 counts a field as right after normalization. Hallucination rate: share of fields absent from the document that got a value.

## Overall and by slice

|  | docs | P | R | F1 | halluc. | ANLS | row F1 | cell F1 |
|---|--:|--:|--:|--:|--:|--:|--:|--:|
| **all** | 50 | 86.5 | 80.8 | 83.6 | 9.5 | 78.0 | 71.2 | 90.2 |
| doc_type: contract | 12 | 73.5 | 71.4 | 72.5 | 57.1 | 83.3 | – | – |
| doc_type: invoice | 22 | 91.1 | 85.1 | 88.0 | 2.2 | 77.5 | 74.4 | 90.8 |
| doc_type: receipt | 16 | 78.0 | 71.1 | 74.4 | 9.1 | 78.5 | 54.5 | 85.4 |
| source: cord | 8 | 63.6 | 53.8 | 58.3 | 9.1 | – | 54.5 | 85.4 |
| source: cuad | 6 | 80.0 | 80.0 | 80.0 | 50.0 | 83.3 | – | – |
| source: deepform | 8 | 78.6 | 68.8 | 73.3 | – | 77.8 | – | – |
| source: kleister_nda | 6 | 70.8 | 68.0 | 69.4 | 60.0 | – | – | – |
| source: sroie | 8 | 83.3 | 78.1 | 80.7 | – | 78.5 | – | – |
| source: synthetic | 14 | 92.3 | 86.7 | 89.4 | 2.2 | 77.5 | 74.4 | 90.8 |
| page_kind: mixed | 1 | 50.0 | 50.0 | 50.0 | – | 68.2 | – | – |
| page_kind: native | 23 | 88.4 | 85.6 | 87.0 | 16.7 | 83.9 | 78.4 | 96.5 |
| page_kind: scanned | 26 | 85.1 | 76.9 | 80.8 | 3.0 | 73.4 | 64.1 | 83.4 |
| degraded: no | 7 | 95.1 | 93.9 | 94.5 | 4.3 | 85.8 | 78.4 | 96.5 |
| degraded: yes | 7 | 89.2 | 79.5 | 84.1 | 0.0 | 68.8 | 68.6 | 82.8 |

## By field

| field | labelled | P | R | F1 | absent | halluc. |
|---|--:|--:|--:|--:|--:|--:|
| amount_due | 1 | 100.0 | 100.0 | 100.0 | 13 | 0.0 |
| currency | 14 | 100.0 | 100.0 | 100.0 | 0 | – |
| customer_address | 14 | 81.8 | 64.3 | 72.0 | 0 | – |
| customer_name | 22 | 83.3 | 68.2 | 75.0 | 0 | – |
| date | 8 | 85.7 | 75.0 | 80.0 | 0 | – |
| due_date | 10 | 100.0 | 90.0 | 94.7 | 4 | 0.0 |
| effective_date | 5 | 66.7 | 80.0 | 72.7 | 1 | 100.0 |
| governing_law | 10 | 88.9 | 80.0 | 84.2 | 2 | 50.0 |
| invoice_date | 14 | 100.0 | 92.9 | 96.3 | 0 | – |
| invoice_number | 10 | 100.0 | 100.0 | 100.0 | 4 | 0.0 |
| merchant_address | 8 | 71.4 | 62.5 | 66.7 | 0 | – |
| merchant_name | 8 | 87.5 | 87.5 | 87.5 | 0 | – |
| parties | 6 | 66.7 | 50.0 | 57.1 | 0 | – |
| payment_terms | 5 | 100.0 | 80.0 | 88.9 | 9 | 0.0 |
| po_number | 7 | 100.0 | 100.0 | 100.0 | 7 | 0.0 |
| subtotal | 19 | 94.1 | 84.2 | 88.9 | 3 | 33.3 |
| tax_total | 11 | 90.0 | 81.8 | 85.7 | 11 | 0.0 |
| term | 2 | 50.0 | 100.0 | 66.7 | 4 | 50.0 |
| title | 6 | 83.3 | 83.3 | 83.3 | 0 | – |
| total_amount | 37 | 85.7 | 81.1 | 83.3 | 1 | 0.0 |
| vendor_address | 14 | 78.6 | 78.6 | 78.6 | 0 | – |
| vendor_name | 14 | 78.6 | 78.6 | 78.6 | 0 | – |
| vendor_tax_id | 10 | 81.8 | 90.0 | 85.7 | 4 | 25.0 |

## Operations

- Parse, native: p50 5.997 s, p95 23.687 s per page (23 documents)
- Parse, scanned: p50 10.23 s, p95 45.119 s per page (26 documents)
- Extract: p50 0.005 s, p95 0.029 s per document
- Failures: 0 parse, 0 extract
- LLM cost: $0.0000
