# Eval 20261213T022731Z-pipeline-dev-small

- Split `dev/small`, 50 documents of at most 10 pages, commit `a0ea3da7d9` plus uncommitted changes
- extractor: `pipeline`, rules: `rules.v4`, schema: `contract.v2, invoice.v1, receipt.v1`, validate: `validate.v2`, parser: `docling:docling=2.156.0:adapter=3:tables=fast`, metrics: `3`, doc_type: `from the label; the classifier is scored by `ppeval classifier``
- All values in percent. F1 counts a field as right after normalization. Hallucination rate: share of fields absent from the document that got a value. Clause F1 (contracts) counts a clause as right if the sentence given overlaps one the annotators marked; it is not part of F1.

## Overall and by slice

|  | docs | P | R | F1 | halluc. | ANLS | row F1 | cell F1 | clause F1 |
|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| **all** | 50 | 95.0 | 87.0 | 90.8 | 1.5 | 90.4 | 88.5 | 93.6 | 66.7 |
| doc_type: contract | 12 | 83.0 | 75.0 | 78.8 | 5.6 | 81.1 | – | – | 66.7 |
| doc_type: invoice | 22 | 97.7 | 88.8 | 93.0 | 0.0 | 89.5 | 92.8 | 94.8 | – |
| doc_type: receipt | 16 | 97.7 | 93.3 | 95.5 | 0.0 | 98.1 | 40.0 | 74.1 | – |
| source: cord | 8 | 91.7 | 84.6 | 88.0 | 0.0 | – | 40.0 | 74.1 | – |
| source: cuad | 6 | 71.4 | 69.0 | 70.2 | 8.3 | 81.1 | – | – | 66.7 |
| source: deepform | 8 | 87.5 | 87.5 | 87.5 | – | 97.2 | – | – | – |
| source: kleister_nda | 6 | 100.0 | 82.6 | 90.5 | 0.0 | – | – | – | – |
| source: sroie | 8 | 100.0 | 96.9 | 98.4 | – | 98.1 | – | – | – |
| source: synthetic | 14 | 98.7 | 88.9 | 93.6 | 0.0 | 88.5 | 92.8 | 94.8 | – |
| page_kind: mixed | 1 | 50.0 | 50.0 | 50.0 | – | 82.6 | – | – | – |
| page_kind: native | 23 | 92.7 | 89.1 | 90.8 | 3.5 | 96.5 | 100.0 | 100.0 | 66.7 |
| page_kind: scanned | 26 | 97.8 | 85.8 | 91.4 | 0.0 | 86.9 | 81.2 | 89.4 | – |
| degraded: no | 5 | 100.0 | 100.0 | 100.0 | 0.0 | 99.7 | 100.0 | 100.0 | – |
| degraded: yes | 9 | 97.8 | 82.4 | 89.5 | 0.0 | 82.2 | 87.6 | 91.0 | – |

## By field

| field | labelled | P | R | F1 | absent | halluc. |
|---|--:|--:|--:|--:|--:|--:|
| amount_due | 1 | 100.0 | 100.0 | 100.0 | 13 | 0.0 |
| assignment | 5 | 100.0 | 80.0 | 88.9 | 1 | 0.0 |
| audit_rights | 0 | 0.0 | – | 0.0 | 6 | 16.7 |
| change_of_control | 1 | 100.0 | 100.0 | 100.0 | 5 | 0.0 |
| covenant_not_to_sue | 1 | 0.0 | 0.0 | 0.0 | 5 | 20.0 |
| currency | 14 | 100.0 | 92.9 | 96.3 | 0 | – |
| customer_address | 14 | 100.0 | 85.7 | 92.3 | 0 | – |
| customer_name | 22 | 95.0 | 86.4 | 90.5 | 0 | – |
| date | 8 | 100.0 | 87.5 | 93.3 | 0 | – |
| due_date | 12 | 100.0 | 83.3 | 90.9 | 2 | 0.0 |
| effective_date | 8 | 83.3 | 62.5 | 71.4 | 3 | 0.0 |
| exclusivity | 1 | 50.0 | 100.0 | 66.7 | 5 | 20.0 |
| expiration_date | 0 | – | – | – | 5 | 0.0 |
| governing_law | 11 | 90.9 | 90.9 | 90.9 | 1 | 0.0 |
| insurance | 0 | – | – | – | 6 | 0.0 |
| invoice_date | 14 | 100.0 | 85.7 | 92.3 | 0 | – |
| invoice_number | 11 | 100.0 | 81.8 | 90.0 | 3 | 0.0 |
| ip_assignment | 0 | – | – | – | 6 | 0.0 |
| liability_cap | 1 | 100.0 | 100.0 | 100.0 | 5 | 0.0 |
| license_grant | 1 | 100.0 | 100.0 | 100.0 | 5 | 0.0 |
| merchant_address | 8 | 100.0 | 100.0 | 100.0 | 0 | – |
| merchant_name | 8 | 100.0 | 100.0 | 100.0 | 0 | – |
| minimum_commitment | 0 | 0.0 | – | 0.0 | 6 | 16.7 |
| no_solicit_employees | 1 | – | 0.0 | 0.0 | 5 | 0.0 |
| non_compete | 0 | – | – | – | 6 | 0.0 |
| parties | 12 | 85.0 | 70.8 | 77.3 | 0 | – |
| payment_terms | 8 | 100.0 | 100.0 | 100.0 | 6 | 0.0 |
| po_number | 5 | 100.0 | 100.0 | 100.0 | 9 | 0.0 |
| renewal_notice_days | 0 | 0.0 | – | 0.0 | 6 | 16.7 |
| renewal_term | 1 | 50.0 | 100.0 | 66.7 | 5 | 20.0 |
| revenue_share | 1 | 100.0 | 100.0 | 100.0 | 5 | 0.0 |
| right_of_first_refusal | 0 | – | – | – | 6 | 0.0 |
| subtotal | 17 | 100.0 | 88.2 | 93.8 | 5 | 0.0 |
| tax_total | 15 | 100.0 | 93.3 | 96.5 | 7 | 0.0 |
| term | 3 | 100.0 | 100.0 | 100.0 | 3 | 0.0 |
| termination_for_convenience | 2 | 50.0 | 50.0 | 50.0 | 4 | 25.0 |
| title | 6 | 66.7 | 66.7 | 66.7 | 0 | – |
| total_amount | 38 | 94.4 | 89.5 | 91.9 | 0 | – |
| uncapped_liability | 1 | – | 0.0 | 0.0 | 5 | 0.0 |
| vendor_address | 14 | 92.3 | 85.7 | 88.9 | 0 | – |
| vendor_name | 14 | 92.9 | 92.9 | 92.9 | 0 | – |
| vendor_tax_id | 10 | 100.0 | 90.0 | 94.7 | 4 | 0.0 |
| warranty_duration | 0 | – | – | – | 6 | 0.0 |

## Operations

- Parse, native: p50 6.63 s, p95 49.934 s per page (23 documents)
- Parse, scanned: p50 11.955 s, p95 26.721 s per page (26 documents)
- Extract: p50 0.007 s, p95 0.064 s per document
- Failures: 0 parse, 0 extract
- LLM cost: $0.0000
