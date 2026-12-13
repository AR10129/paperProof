# Eval 20261213T174516Z-pipeline-dev-contracts

- Split `dev/contracts`, 32 documents of at most 60 pages, commit `56584c0309` plus uncommitted changes
- extractor: `pipeline`, rules: `rules.v6`, schema: `contract.v2, invoice.v1, receipt.v1`, validate: `validate.v2`, parser: `docling:docling=2.156.0:adapter=3:tables=fast`, metrics: `3`, doc_type: `from the label; the classifier is scored by `ppeval classifier``
- All values in percent. F1 counts a field as right after normalization. Hallucination rate: share of fields absent from the document that got a value. Clause F1 (contracts) counts a clause as right if the sentence given overlaps one the annotators marked; it is not part of F1.

## Overall and by slice

|  | docs | P | R | F1 | halluc. | ANLS | row F1 | cell F1 | clause F1 |
|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| **all** | 32 | 78.5 | 74.4 | 76.4 | 10.0 | 77.5 | – | – | 71.2 |
| doc_type: contract | 32 | 78.5 | 74.4 | 76.4 | 10.0 | 77.5 | – | – | 71.2 |
| source: cuad | 24 | 75.6 | 72.3 | 73.9 | 7.1 | 77.5 | – | – | 71.2 |
| source: kleister_nda | 8 | 92.9 | 83.9 | 88.1 | 25.0 | – | – | – | – |
| page_kind: mixed | 1 | 100.0 | 83.3 | 90.9 | 0.0 | 100.0 | – | – | 66.7 |
| page_kind: native | 31 | 77.8 | 74.1 | 75.9 | 10.2 | 76.5 | – | – | 71.5 |

## By field

| field | labelled | P | R | F1 | absent | halluc. |
|---|--:|--:|--:|--:|--:|--:|
| assignment | 17 | 94.1 | 94.1 | 94.1 | 7 | 14.3 |
| audit_rights | 7 | 75.0 | 85.7 | 80.0 | 17 | 5.9 |
| change_of_control | 5 | 100.0 | 60.0 | 75.0 | 19 | 0.0 |
| covenant_not_to_sue | 5 | 100.0 | 60.0 | 75.0 | 19 | 0.0 |
| effective_date | 26 | 79.2 | 73.1 | 76.0 | 4 | 25.0 |
| exclusivity | 8 | 45.5 | 62.5 | 52.6 | 16 | 25.0 |
| expiration_date | 7 | 100.0 | 85.7 | 92.3 | 15 | 0.0 |
| governing_law | 27 | 92.6 | 92.6 | 92.6 | 5 | 0.0 |
| insurance | 5 | 60.0 | 60.0 | 60.0 | 19 | 0.0 |
| ip_assignment | 2 | 50.0 | 100.0 | 66.7 | 22 | 9.1 |
| liability_cap | 8 | 88.9 | 100.0 | 94.1 | 16 | 6.2 |
| license_grant | 9 | 100.0 | 100.0 | 100.0 | 15 | 0.0 |
| minimum_commitment | 8 | 62.5 | 62.5 | 62.5 | 16 | 6.2 |
| no_solicit_employees | 3 | 100.0 | 66.7 | 80.0 | 21 | 0.0 |
| non_compete | 3 | 0.0 | 0.0 | 0.0 | 21 | 4.8 |
| parties | 32 | 77.3 | 69.9 | 73.4 | 0 | – |
| renewal_notice_days | 2 | 25.0 | 50.0 | 33.3 | 21 | 14.3 |
| renewal_term | 9 | 80.0 | 88.9 | 84.2 | 15 | 6.7 |
| revenue_share | 5 | 37.5 | 60.0 | 46.2 | 19 | 15.8 |
| right_of_first_refusal | 1 | 0.0 | 0.0 | 0.0 | 23 | 13.0 |
| term | 3 | 75.0 | 100.0 | 85.7 | 5 | 20.0 |
| termination_for_convenience | 6 | 37.5 | 50.0 | 42.9 | 18 | 22.2 |
| title | 24 | 69.6 | 66.7 | 68.1 | 0 | – |
| uncapped_liability | 4 | 40.0 | 50.0 | 44.4 | 20 | 10.0 |
| warranty_duration | 2 | 100.0 | 50.0 | 66.7 | 22 | 0.0 |

## Operations

- Parse, native: p50 4.624 s, p95 8.613 s per page (31 documents)
- Extract: p50 0.048 s, p95 0.228 s per document
- Failures: 0 parse, 0 extract
- LLM cost: $0.0000
