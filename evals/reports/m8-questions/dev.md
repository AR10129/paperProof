# Questions: dev/calibration, 30 invoices and 30 receipts, all contracts

`fields.v2`. 1265 questions. Percent.

| | answerable | right | right when answered | citations right | not answerable | refused |
|---|--:|--:|--:|--:|--:|--:|
| contract | 336 | 70.8 | 87.8 | 87.5 | 396 | 91.9 |
| contract, all documents | 76 | 65.8 | 76.9 | 63.5 | 0 | – |
| invoice | 212 | 78.3 | 88.3 | 88.3 | 58 | 100.0 |
| invoice, all documents | 34 | 85.3 | 93.5 | 93.5 | 17 | 100.0 |
| receipt | 76 | 76.3 | 89.2 | 89.2 | 60 | 100.0 |

Is the answer among the first k passages (recall@k)?

| | words @5 | @10 | meaning @5 | @10 | both @5 | @10 | reranked @5 | @10 |
|---|--:|--:|--:|--:|--:|--:|--:|--:|
| contract | 64.0 | 71.7 | 72.9 | 86.6 | 72.9 | 87.2 | 83.0 | 89.9 |
| contract, all documents | 28.9 | 35.5 | 48.7 | 52.6 | 44.7 | 59.2 | 52.6 | 65.8 |
| invoice | 52.8 | 52.8 | 84.0 | 86.8 | 84.4 | 86.8 | 85.4 | 86.8 |
| invoice, all documents | 76.5 | 76.5 | 88.2 | 88.2 | 88.2 | 88.2 | 88.2 | 88.2 |
| receipt | 36.8 | 36.8 | 84.2 | 84.2 | 84.2 | 84.2 | 84.2 | 84.2 |

Without the extracted fields (only the reading model):

| | right | right when answered | refused rightly | seconds, median | p95 |
|---|--:|--:|--:|--:|--:|
| contract | 19.0 | 70.3 | 98.2 | 1.685 | 3.443 |
| contract, all documents | 23.7 | 41.9 | – | 1.678 | 4.009 |
| invoice | 13.2 | 93.3 | 100.0 | 0.304 | 1.985 |
| invoice, all documents | 32.4 | 84.6 | 100.0 | 0.123 | 0.554 |
| receipt | 1.3 | 50.0 | 100.0 | 0.08 | 0.527 |
