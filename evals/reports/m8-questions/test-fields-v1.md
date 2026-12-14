# Questions: test/contracts, test/small, test_unseen_layout/small

1410 questions. Percent.

| | answerable | right | right when answered | citations right | not answerable | refused |
|---|--:|--:|--:|--:|--:|--:|
| contract | 406 | 53.2 | 72.2 | 71.8 | 360 | 76.7 |
| contract, all documents | 80 | 46.3 | 64.9 | 50.0 | 0 | – |
| invoice | 321 | 67.6 | 75.3 | 75.3 | 84 | 94.0 |
| invoice, all documents | 60 | 76.7 | 82.1 | 82.1 | 30 | 100.0 |
| receipt | 37 | 59.5 | 71.0 | 71.0 | 32 | 100.0 |

Is the answer among the first k passages (recall@k)?

| | words @5 | @10 | meaning @5 | @10 | both @5 | @10 | reranked @5 | @10 |
|---|--:|--:|--:|--:|--:|--:|--:|--:|
| contract | 66.5 | 76.6 | 68.7 | 81.5 | 73.2 | 83.3 | 79.3 | 86.2 |
| contract, all documents | 35.0 | 41.2 | 40.0 | 51.2 | 43.8 | 61.3 | 53.7 | 70.0 |
| invoice | 32.7 | 33.0 | 84.1 | 85.0 | 84.1 | 85.0 | 84.1 | 85.0 |
| invoice, all documents | 73.3 | 73.3 | 81.7 | 85.0 | 83.3 | 85.0 | 85.0 | 85.0 |
| receipt | 16.2 | 16.2 | 89.2 | 89.2 | 89.2 | 89.2 | 89.2 | 89.2 |

Without the extracted fields (only the reading model):

| | right | right when answered | refused rightly | seconds, median | p95 |
|---|--:|--:|--:|--:|--:|
| contract | 17.5 | 74.0 | 95.6 | 1.402 | 2.937 |
| contract, all documents | 23.7 | 65.5 | – | 1.317 | 3.28 |
| invoice | 6.9 | 100.0 | 100.0 | 0.164 | 0.944 |
| invoice, all documents | 13.3 | 72.7 | 100.0 | 0.084 | 0.38 |
| receipt | 0.0 | – | 100.0 | 0.078 | 0.452 |
