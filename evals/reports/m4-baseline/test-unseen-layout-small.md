# Eval 20261212T173014Z-rules-baseline-test_unseen_layout-small

- Split `test_unseen_layout/small`, 20 documents of at most 10 pages, commit `6710402f3f` plus uncommitted changes
- extractor: `rules-baseline`, rules: `rules.v2`, schema: `v1`, parser: `docling:docling=2.156.0:adapter=2:tables=fast`, metrics: `2`, doc_type: `from the label (classify is built in M5)`
- All values in percent. F1 counts a field as right after normalization. Hallucination rate: share of fields absent from the document that got a value.

## Overall and by slice

|  | docs | P | R | F1 | halluc. | ANLS | row F1 | cell F1 |
|---|--:|--:|--:|--:|--:|--:|--:|--:|
| **all** | 20 | 85.8 | 59.2 | 70.0 | 3.6 | 57.5 | 81.2 | 87.6 |
| doc_type: invoice | 20 | 85.8 | 59.2 | 70.0 | 3.6 | 57.5 | 81.2 | 87.6 |
| source: synthetic | 20 | 85.8 | 59.2 | 70.0 | 3.6 | 57.5 | 81.2 | 87.6 |
| page_kind: native | 12 | 90.8 | 80.4 | 85.3 | 3.1 | 84.4 | 90.0 | 93.1 |
| page_kind: scanned | 8 | 68.4 | 26.8 | 38.5 | 4.3 | 17.0 | 19.5 | 45.9 |
| degraded: no | 12 | 90.8 | 80.4 | 85.3 | 3.1 | 84.4 | 90.0 | 93.1 |
| degraded: yes | 8 | 68.4 | 26.8 | 38.5 | 4.3 | 17.0 | 19.5 | 45.9 |

## By field

| field | labelled | P | R | F1 | absent | halluc. |
|---|--:|--:|--:|--:|--:|--:|
| amount_due | 2 | 100.0 | 100.0 | 100.0 | 18 | 0.0 |
| currency | 20 | 100.0 | 50.0 | 66.7 | 0 | – |
| customer_address | 20 | 70.0 | 35.0 | 46.7 | 0 | – |
| customer_name | 20 | 100.0 | 50.0 | 66.7 | 0 | – |
| due_date | 17 | 100.0 | 76.5 | 86.7 | 3 | 0.0 |
| invoice_date | 20 | 100.0 | 75.0 | 85.7 | 0 | – |
| invoice_number | 20 | 100.0 | 60.0 | 75.0 | 0 | – |
| payment_terms | 10 | 87.5 | 70.0 | 77.8 | 10 | 0.0 |
| po_number | 6 | 100.0 | 66.7 | 80.0 | 14 | 0.0 |
| subtotal | 20 | 100.0 | 65.0 | 78.8 | 0 | – |
| tax_total | 13 | 55.6 | 38.5 | 45.5 | 7 | 0.0 |
| total_amount | 20 | 100.0 | 70.0 | 82.3 | 0 | – |
| vendor_address | 20 | 50.0 | 40.0 | 44.4 | 0 | – |
| vendor_name | 20 | 68.4 | 65.0 | 66.7 | 0 | – |
| vendor_tax_id | 17 | 85.7 | 70.6 | 77.4 | 3 | 66.7 |

## Operations

- Parse, native: p50 6.528 s, p95 17.578 s per page (12 documents)
- Parse, scanned: p50 9.605 s, p95 70.373 s per page (8 documents)
- Extract: p50 0.003 s, p95 0.01 s per document
- Failures: 0 parse, 0 extract
- LLM cost: $0.0000
