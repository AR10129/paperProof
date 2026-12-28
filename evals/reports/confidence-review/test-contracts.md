# Eval 20261213T190918Z-pipeline-test-contracts

- Split `test/contracts`, 55 documents of at most 60 pages, commit `56584c0309` plus uncommitted changes
- extractor: `pipeline`, rules: `rules.v6`, schema: `contract.v2, invoice.v1, receipt.v1`, validate: `validate.v2`, parser: `docling:docling=2.156.0:adapter=3:tables=fast`, metrics: `3`, doc_type: `from the label; the classifier is scored by `ppeval classifier``
- All values in percent. F1 counts a field as right after normalization. Hallucination rate: share of fields absent from the document that got a value. Clause F1 (contracts) counts a clause as right if the sentence given overlaps one the annotators marked; it is not part of F1.

## Overall and by slice

|  | docs | P | R | F1 | halluc. | ANLS | row F1 | cell F1 | clause F1 |
|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| **all** | 55 | 82.5 | 77.8 | 80.1 | 7.0 | 88.6 | – | – | 69.6 |
| doc_type: contract | 55 | 82.5 | 77.8 | 80.1 | 7.0 | 88.6 | – | – | 69.6 |
| source: cuad | 40 | 82.0 | 75.2 | 78.5 | 5.5 | 88.6 | – | – | 69.6 |
| source: kleister_nda | 15 | 84.1 | 86.9 | 85.5 | 15.4 | – | – | – | – |
| page_kind: mixed | 4 | 66.7 | 78.3 | 72.0 | 14.3 | 100.0 | – | – | 72.7 |
| page_kind: native | 51 | 84.3 | 77.7 | 80.9 | 6.3 | 87.4 | – | – | 69.2 |

## By field

| field | labelled | P | R | F1 | absent | halluc. |
|---|--:|--:|--:|--:|--:|--:|
| assignment | 32 | 90.3 | 87.5 | 88.9 | 8 | 0.0 |
| audit_rights | 20 | 90.5 | 95.0 | 92.7 | 20 | 5.0 |
| change_of_control | 8 | 53.8 | 87.5 | 66.7 | 32 | 18.8 |
| covenant_not_to_sue | 8 | 80.0 | 50.0 | 61.5 | 32 | 0.0 |
| effective_date | 44 | 79.5 | 79.5 | 79.5 | 6 | 33.3 |
| exclusivity | 13 | 45.0 | 69.2 | 54.5 | 27 | 33.3 |
| expiration_date | 7 | 80.0 | 57.1 | 66.7 | 31 | 0.0 |
| governing_law | 47 | 100.0 | 95.7 | 97.8 | 8 | 0.0 |
| insurance | 13 | 92.3 | 92.3 | 92.3 | 27 | 0.0 |
| ip_assignment | 11 | 55.6 | 45.5 | 50.0 | 29 | 10.3 |
| liability_cap | 23 | 85.7 | 78.3 | 81.8 | 17 | 5.9 |
| license_grant | 21 | 89.5 | 81.0 | 85.0 | 19 | 5.3 |
| minimum_commitment | 14 | 33.3 | 50.0 | 40.0 | 26 | 38.5 |
| no_solicit_employees | 1 | 100.0 | 100.0 | 100.0 | 39 | 0.0 |
| non_compete | 9 | 25.0 | 22.2 | 23.5 | 31 | 3.2 |
| parties | 55 | 78.5 | 71.1 | 74.6 | 0 | – |
| renewal_notice_days | 6 | 50.0 | 83.3 | 62.5 | 33 | 12.1 |
| renewal_term | 18 | 86.7 | 72.2 | 78.8 | 22 | 9.1 |
| revenue_share | 15 | 44.4 | 53.3 | 48.5 | 25 | 28.0 |
| right_of_first_refusal | 5 | 71.4 | 100.0 | 83.3 | 35 | 5.7 |
| term | 7 | 100.0 | 57.1 | 72.7 | 8 | 0.0 |
| termination_for_convenience | 9 | 46.7 | 77.8 | 58.3 | 31 | 25.8 |
| title | 40 | 84.6 | 82.5 | 83.5 | 0 | – |
| uncapped_liability | 6 | 45.5 | 83.3 | 58.8 | 34 | 17.6 |
| warranty_duration | 4 | 20.0 | 25.0 | 22.2 | 36 | 5.6 |

## Operations

- Parse, native: p50 4.384 s, p95 8.508 s per page (51 documents)
- Extract: p50 0.054 s, p95 0.177 s per document
- Failures: 0 parse, 0 extract
- LLM cost: $0.0000
