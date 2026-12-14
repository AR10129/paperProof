# M8: questions with quoted answers

`quote.v1` with `fields.v2`. Percent.

## Result

`test`, run once with everything frozen. The questions were written by Gemini from descriptions of the topics, and
nobody read them before the run. 1410 questions on 98 documents.

| | right | right when answered | refused rightly |
|---|--:|--:|--:|
| one contract | 64.0 | 85.5 | 89.2 |
| a contract among all documents | 53.7 | 71.7 | – |
| one invoice | 73.8 | 90.8 | 100 |
| an invoice among all documents | 63.3 | 86.4 | 100 |
| one receipt | 73.0 | 84.4 | 100 |
| **all** | **66.9** | **86.3** | **92.3** |

"Right": the first quote holds the labelled text. "Refused rightly": no answer is in the document, and none was
given. **The aim of 90% correct refusals is met over all questions (467 of 506), and just missed for contracts alone**
(321 of 360).

- **About one answer in seven is wrong**, so the quote still has to be looked at. Contracts among many documents are the
  weakest: more than one in four.
- **About one question in five that has an answer gets "not found"** (203 of 904).

## The first `test` run failed, and why

The first version matched a question to an extracted field by comparing it with a few short descriptions, which had
been improved on the `dev` wordings. On `test`, with other wordings by the same author, it refused only 82.4% and
72.2% of the answers about contracts were right. "Who issued this bill?" was answered with the invoice date.

It was replaced by a classifier trained on 1100 ways of asking. The old `test` wordings had been read by then,
so they were retired, and new ones came from somebody else. Both matchers on the same 184 new wordings:

| | old | new |
|---|--:|--:|
| about a field (156): the right one | 117 | 142 |
| the wrong one | 36 | 4 |
| no field, so the passages are read | 3 | 10 |
| about something without a field (28), given one all the same | 4 | 0 |

The end-to-end numbers of the two runs cannot be compared directly: the documents are the same, the questions are
not, and the new ones are somewhat easier (the old matcher does better on them too).

## `dev`

| | right | right when answered | refused rightly |
|---|--:|--:|--:|
| one contract | 70.8 | 87.8 | 91.9 |
| a contract among all documents | 65.8 | 76.9 | – |
| one invoice | 78.3 | 88.3 | 100 |
| an invoice among all documents | 85.3 | 93.5 | 100 |
| one receipt | 76.3 | 89.2 | 100 |

Does each part earn its place? One contract:

| Answer among the first 5 passages | |
|---|--:|
| words | 64.0 |
| meaning | 72.9 |
| both | 72.9 |
| both, reranked | 83.0 |

| | right | right when answered | refused rightly |
|---|--:|--:|--:|
| extracted fields, then the reading model | 70.8 | 87.8 | 91.9 |
| only the reading model | 19.0 | 70.3 | 98.2 |

Words add nothing to meaning inside one contract. They are there for names and numbers across all documents.

**Speed**: 1.6 s per contract question (median), 3.3 s at the 95th percentile, 4 CPU threads, no GPU. That is the
answering alone, on the host. Three questions through the API with the whole stack running on the same 8 GB laptop
took 3 to 5 s. `worker-qa` used 0.8 GB.

## What this does not show

- Gemini's questions are well-formed and were written from a description of the topic. Real users are less clear and ask
  about other things too.
- The questions follow the labels of CUAD and the invoice sets: one fact or clause each. Nothing here needs two places
  combined. FinanceBench and DocVQA were not run.
- 92% of the invoice questions on `test` are about synthetic invoices.
- The `test` documents had been used in the first run. Its failures were read, but nothing was changed because of a document.
- For `dev`, only the questions that the last training changed (251 of 1265) were asked again; the others kept their answers.

## Files

[dev.md](dev.md), [test.md](test.md): all groups, recall at 5 and 10 for each search, with and without fields.
[dev-fields-v1.md](dev-fields-v1.md), [test-fields-v1.md](test-fields-v1.md): the first version.

Reproduce: `ppeval ask-fields` (the matcher alone), `ppeval qa dev/calibration --limit 30 --out dev.jsonl`,
`ppeval qa test/contracts test/small test_unseen_layout/small --out test.jsonl`.
