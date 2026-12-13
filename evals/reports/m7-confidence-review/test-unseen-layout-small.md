# Eval 20261213T190928Z-pipeline-test_unseen_layout-small

- Split `test_unseen_layout/small`, 20 documents of at most 10 pages, commit `56584c0309` plus uncommitted changes
- extractor: `pipeline`, rules: `rules.v6`, schema: `contract.v2, invoice.v1, receipt.v1`, validate: `validate.v2`, parser: `docling:docling=2.156.0:adapter=3:tables=fast`, metrics: `3`, doc_type: `from the label; the classifier is scored by `ppeval classifier``
- All values in percent. F1 counts a field as right after normalization. Hallucination rate: share of fields absent from the document that got a value. Clause F1 (contracts) counts a clause as right if the sentence given overlaps one the annotators marked; it is not part of F1.

## Overall and by slice

|  | docs | P | R | F1 | halluc. | ANLS | row F1 | cell F1 | clause F1 |
|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| **all** | 20 | 96.9 | 89.4 | 93.0 | 0.0 | 87.5 | 85.5 | 88.3 | – |
| doc_type: invoice | 20 | 96.9 | 89.4 | 93.0 | 0.0 | 87.5 | 85.5 | 88.3 | – |
| source: synthetic | 20 | 96.9 | 89.4 | 93.0 | 0.0 | 87.5 | 85.5 | 88.3 | – |
| page_kind: native | 12 | 100.0 | 100.0 | 100.0 | 0.0 | 100.0 | 90.0 | 93.1 | – |
| page_kind: scanned | 8 | 91.0 | 73.2 | 81.1 | 0.0 | 68.7 | 53.7 | 53.5 | – |
| degraded: no | 12 | 100.0 | 100.0 | 100.0 | 0.0 | 100.0 | 90.0 | 93.1 | – |
| degraded: yes | 8 | 91.0 | 73.2 | 81.1 | 0.0 | 68.7 | 53.7 | 53.5 | – |

## By field

| field | labelled | P | R | F1 | absent | halluc. |
|---|--:|--:|--:|--:|--:|--:|
| amount_due | 2 | 100.0 | 100.0 | 100.0 | 18 | 0.0 |
| currency | 20 | 100.0 | 90.0 | 94.7 | 0 | – |
| customer_address | 20 | 100.0 | 85.0 | 91.9 | 0 | – |
| customer_name | 20 | 100.0 | 85.0 | 91.9 | 0 | – |
| due_date | 17 | 100.0 | 94.1 | 97.0 | 3 | 0.0 |
| invoice_date | 20 | 100.0 | 95.0 | 97.4 | 0 | – |
| invoice_number | 20 | 100.0 | 90.0 | 94.7 | 0 | – |
| payment_terms | 10 | 100.0 | 90.0 | 94.7 | 10 | 0.0 |
| po_number | 6 | 100.0 | 100.0 | 100.0 | 14 | 0.0 |
| subtotal | 20 | 100.0 | 90.0 | 94.7 | 0 | – |
| tax_total | 13 | 91.7 | 84.6 | 88.0 | 7 | 0.0 |
| total_amount | 20 | 88.9 | 80.0 | 84.2 | 0 | – |
| vendor_address | 20 | 90.0 | 90.0 | 90.0 | 0 | – |
| vendor_name | 20 | 90.0 | 90.0 | 90.0 | 0 | – |
| vendor_tax_id | 17 | 100.0 | 94.1 | 97.0 | 3 | 0.0 |

## Operations

- Parse, native: p50 6.305 s, p95 15.246 s per page (12 documents)
- Parse, scanned: p50 10.56 s, p95 63.987 s per page (8 documents)
- Extract: p50 0.006 s, p95 0.021 s per document
- Failures: 0 parse, 0 extract
- LLM cost: $0.0000
