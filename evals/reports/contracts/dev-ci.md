# Eval 20261213T022736Z-pipeline-dev-ci

- Split `dev/ci`, 50 documents of at most 10 pages, commit `a0ea3da7d9` plus uncommitted changes
- extractor: `pipeline`, rules: `rules.v4`, schema: `contract.v2, invoice.v1, receipt.v1`, validate: `validate.v2`, parser: `docling:docling=2.156.0:adapter=3:tables=fast`, metrics: `3`, doc_type: `from the label; the classifier is scored by `ppeval classifier``
- All values in percent. F1 counts a field as right after normalization. Hallucination rate: share of fields absent from the document that got a value. Clause F1 (contracts) counts a clause as right if the sentence given overlaps one the annotators marked; it is not part of F1.

## Overall and by slice

|  | docs | P | R | F1 | halluc. | ANLS | row F1 | cell F1 | clause F1 |
|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| **all** | 50 | 95.4 | 89.9 | 92.6 | 2.9 | 91.1 | 86.9 | 90.4 | 76.1 |
| doc_type: contract | 10 | 76.0 | 74.5 | 75.2 | 16.7 | 85.4 | – | – | 76.1 |
| doc_type: invoice | 40 | 97.6 | 91.5 | 94.4 | 0.9 | 91.4 | 86.9 | 90.4 | – |
| source: cuad | 10 | 76.0 | 74.5 | 75.2 | 16.7 | 85.4 | – | – | 76.1 |
| source: synthetic | 40 | 97.6 | 91.5 | 94.4 | 0.9 | 91.4 | 86.9 | 90.4 | – |
| page_kind: native | 26 | 95.1 | 94.3 | 94.7 | 4.8 | 98.2 | 97.7 | 99.6 | 76.1 |
| page_kind: scanned | 24 | 95.7 | 86.0 | 90.6 | 1.4 | 85.8 | 76.5 | 81.4 | – |
| degraded: no | 16 | 100.0 | 99.5 | 99.7 | 0.0 | 99.9 | 97.7 | 99.6 | – |
| degraded: yes | 24 | 95.7 | 86.0 | 90.6 | 1.4 | 85.8 | 76.5 | 81.4 | – |

## By field

| field | labelled | P | R | F1 | absent | halluc. |
|---|--:|--:|--:|--:|--:|--:|
| amount_due | 2 | 100.0 | 100.0 | 100.0 | 38 | 0.0 |
| assignment | 8 | 100.0 | 87.5 | 93.3 | 2 | 0.0 |
| audit_rights | 2 | 66.7 | 100.0 | 80.0 | 8 | 12.5 |
| change_of_control | 1 | 100.0 | 100.0 | 100.0 | 9 | 0.0 |
| covenant_not_to_sue | 2 | 50.0 | 50.0 | 50.0 | 8 | 12.5 |
| currency | 40 | 100.0 | 95.0 | 97.4 | 0 | – |
| customer_address | 40 | 100.0 | 92.5 | 96.1 | 0 | – |
| customer_name | 40 | 100.0 | 92.5 | 96.1 | 0 | – |
| due_date | 32 | 100.0 | 90.6 | 95.1 | 8 | 0.0 |
| effective_date | 9 | 75.0 | 66.7 | 70.6 | 0 | – |
| exclusivity | 3 | 60.0 | 100.0 | 75.0 | 7 | 28.6 |
| expiration_date | 2 | 100.0 | 50.0 | 66.7 | 7 | 0.0 |
| governing_law | 9 | 88.9 | 88.9 | 88.9 | 1 | 0.0 |
| insurance | 1 | 100.0 | 100.0 | 100.0 | 9 | 0.0 |
| invoice_date | 40 | 100.0 | 92.5 | 96.1 | 0 | – |
| invoice_number | 31 | 100.0 | 87.1 | 93.1 | 9 | 0.0 |
| ip_assignment | 0 | – | – | – | 10 | 0.0 |
| liability_cap | 3 | 100.0 | 100.0 | 100.0 | 7 | 0.0 |
| license_grant | 5 | 100.0 | 100.0 | 100.0 | 5 | 0.0 |
| minimum_commitment | 3 | 66.7 | 66.7 | 66.7 | 7 | 14.3 |
| no_solicit_employees | 1 | – | 0.0 | 0.0 | 9 | 0.0 |
| non_compete | 2 | 33.3 | 50.0 | 40.0 | 8 | 25.0 |
| parties | 10 | 84.2 | 76.2 | 80.0 | 0 | – |
| payment_terms | 23 | 86.4 | 82.6 | 84.4 | 17 | 0.0 |
| po_number | 13 | 100.0 | 100.0 | 100.0 | 27 | 0.0 |
| renewal_notice_days | 0 | 0.0 | – | 0.0 | 10 | 30.0 |
| renewal_term | 4 | 60.0 | 75.0 | 66.7 | 6 | 16.7 |
| revenue_share | 2 | 66.7 | 100.0 | 80.0 | 8 | 12.5 |
| right_of_first_refusal | 1 | 0.0 | 0.0 | 0.0 | 9 | 22.2 |
| subtotal | 40 | 100.0 | 92.5 | 96.1 | 0 | – |
| tax_total | 31 | 96.7 | 93.5 | 95.1 | 9 | 0.0 |
| termination_for_convenience | 3 | 66.7 | 66.7 | 66.7 | 7 | 14.3 |
| title | 10 | 70.0 | 70.0 | 70.0 | 0 | – |
| total_amount | 40 | 100.0 | 95.0 | 97.4 | 0 | – |
| uncapped_liability | 3 | 100.0 | 66.7 | 80.0 | 7 | 0.0 |
| vendor_address | 40 | 92.1 | 87.5 | 89.7 | 0 | – |
| vendor_name | 40 | 92.5 | 92.5 | 92.5 | 0 | – |
| vendor_tax_id | 30 | 96.3 | 86.7 | 91.2 | 10 | 10.0 |
| warranty_duration | 0 | – | – | – | 10 | 0.0 |

## Operations

- Parse, native: p50 6.5 s, p95 23.703 s per page (26 documents)
- Parse, scanned: p50 15.148 s, p95 23.505 s per page (24 documents)
- Extract: p50 0.007 s, p95 0.048 s per document
- Failures: 0 parse, 0 extract
- LLM cost: $0.0000
