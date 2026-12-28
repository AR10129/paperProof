# Questions: test/contracts, test/small, test_unseen_layout/small, wordings by Gemini

`fields.v2`. 1410 questions. Percent.

| | answerable | right | right when answered | citations right | not answerable | refused |
|---|--:|--:|--:|--:|--:|--:|
| contract | 406 | 64.0 | 85.5 | 85.5 | 360 | 89.2 |
| contract, all documents | 80 | 53.7 | 71.7 | 55.1 | 0 | – |
| invoice | 321 | 73.8 | 90.8 | 90.8 | 84 | 100.0 |
| invoice, all documents | 60 | 63.3 | 86.4 | 86.4 | 30 | 100.0 |
| receipt | 37 | 73.0 | 84.4 | 84.4 | 32 | 100.0 |

Is the answer among the first k passages (recall@k)?

| | words @5 | @10 | meaning @5 | @10 | both @5 | @10 | reranked @5 | @10 |
|---|--:|--:|--:|--:|--:|--:|--:|--:|
| contract | 59.1 | 66.0 | 70.9 | 81.3 | 66.7 | 81.3 | 76.4 | 86.2 |
| contract, all documents | 32.5 | 37.5 | 46.3 | 53.7 | 48.7 | 58.8 | 52.5 | 60.0 |
| invoice | 45.2 | 45.2 | 83.8 | 85.0 | 83.8 | 85.0 | 84.4 | 85.0 |
| invoice, all documents | 68.3 | 68.3 | 83.3 | 85.0 | 83.3 | 85.0 | 85.0 | 85.0 |
| receipt | 51.4 | 51.4 | 89.2 | 89.2 | 89.2 | 89.2 | 89.2 | 89.2 |

Without the extracted fields (only the reading model):

| | right | right when answered | refused rightly | seconds, median | p95 |
|---|--:|--:|--:|--:|--:|
| contract | 11.1 | 73.8 | 97.5 | 1.621 | 3.269 |
| contract, all documents | 22.5 | 62.1 | – | 1.491 | 3.146 |
| invoice | 10.3 | 97.1 | 100.0 | 0.187 | 1.436 |
| invoice, all documents | 11.7 | 70.0 | 100.0 | 0.096 | 0.845 |
| receipt | 0.0 | – | 100.0 | 0.082 | 0.456 |
