# Eval 20261213T022711Z-pipeline-test-contracts

- Split `test/contracts`, 55 documents of at most 60 pages, commit `a0ea3da7d9` plus uncommitted changes
- extractor: `pipeline`, rules: `rules.v4`, schema: `contract.v2, invoice.v1, receipt.v1`, validate: `validate.v2`, parser: `docling:docling=2.156.0:adapter=3:tables=fast`, metrics: `3`, doc_type: `from the label; the classifier is scored by `ppeval classifier``
- All values in percent. F1 counts a field as right after normalization. Hallucination rate: share of fields absent from the document that got a value. Clause F1 (contracts) counts a clause as right if the sentence given overlaps one the annotators marked; it is not part of F1.

## Overall and by slice

|  | docs | P | R | F1 | halluc. | ANLS | row F1 | cell F1 | clause F1 |
|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| **all** | 55 | 82.1 | 77.1 | 79.5 | 5.8 | 88.6 | – | – | 70.0 |
| doc_type: contract | 55 | 82.1 | 77.1 | 79.5 | 5.8 | 88.6 | – | – | 70.0 |
| source: cuad | 40 | 81.8 | 74.3 | 77.9 | 4.1 | 88.6 | – | – | 70.0 |
| source: kleister_nda | 15 | 82.8 | 86.9 | 84.8 | 15.4 | – | – | – | – |
| page_kind: mixed | 4 | 65.4 | 73.9 | 69.4 | 0.0 | 100.0 | – | – | 72.7 |
| page_kind: native | 51 | 83.9 | 77.3 | 80.5 | 6.3 | 87.4 | – | – | 69.6 |

## By field

| field | labelled | P | R | F1 | absent | halluc. |
|---|--:|--:|--:|--:|--:|--:|
| assignment | 32 | 87.5 | 87.5 | 87.5 | 8 | 12.5 |
| audit_rights | 20 | 95.0 | 95.0 | 95.0 | 20 | 5.0 |
| change_of_control | 8 | 46.7 | 87.5 | 60.9 | 32 | 21.9 |
| covenant_not_to_sue | 8 | 83.3 | 62.5 | 71.4 | 32 | 0.0 |
| effective_date | 44 | 77.3 | 77.3 | 77.3 | 6 | 33.3 |
| exclusivity | 13 | 52.9 | 69.2 | 60.0 | 27 | 25.9 |
| expiration_date | 7 | 75.0 | 42.9 | 54.5 | 31 | 0.0 |
| governing_law | 47 | 100.0 | 95.7 | 97.8 | 8 | 0.0 |
| insurance | 13 | 92.3 | 92.3 | 92.3 | 27 | 0.0 |
| ip_assignment | 11 | 55.6 | 45.5 | 50.0 | 29 | 10.3 |
| liability_cap | 23 | 85.7 | 78.3 | 81.8 | 17 | 5.9 |
| license_grant | 21 | 89.5 | 81.0 | 85.0 | 19 | 5.3 |
| minimum_commitment | 14 | 29.2 | 50.0 | 36.8 | 26 | 42.3 |
| no_solicit_employees | 1 | 100.0 | 100.0 | 100.0 | 39 | 0.0 |
| non_compete | 9 | 36.4 | 44.4 | 40.0 | 31 | 9.7 |
| parties | 55 | 78.5 | 71.1 | 74.6 | 0 | – |
| renewal_notice_days | 6 | 55.6 | 83.3 | 66.7 | 33 | 9.1 |
| renewal_term | 18 | 86.7 | 72.2 | 78.8 | 22 | 9.1 |
| revenue_share | 15 | 42.1 | 53.3 | 47.1 | 25 | 36.0 |
| right_of_first_refusal | 5 | 66.7 | 80.0 | 72.7 | 35 | 2.9 |
| term | 7 | 80.0 | 57.1 | 66.7 | 8 | 0.0 |
| termination_for_convenience | 9 | 46.2 | 66.7 | 54.5 | 31 | 22.6 |
| title | 40 | 84.6 | 82.5 | 83.5 | 0 | – |
| uncapped_liability | 6 | 50.0 | 66.7 | 57.1 | 34 | 11.8 |
| warranty_duration | 4 | 50.0 | 50.0 | 50.0 | 36 | 2.8 |

## Operations

- Parse, native: p50 4.384 s, p95 8.508 s per page (51 documents)
- Extract: p50 0.045 s, p95 0.161 s per document
- Failures: 0 parse, 0 extract
- LLM cost: $0.0000
