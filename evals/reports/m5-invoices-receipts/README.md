# M5: invoices and receipts

`pipeline`: `rules.v3` + validation, no LLM. Percent. M4 is [`rules.v2`](../m4-baseline/README.md).

| subset | docs | P | R | F1 | M4 F1 | hallucination | row F1 | M4 row F1 |
|---|--:|--:|--:|--:|--:|--:|--:|--:|
| [dev/small](dev-small.md) | 50 | 95.5 | 87.3 | 91.2 | 64.6 | 3.6 | 88.5 | 68.9 |
| [dev/ci](dev-ci.md) | 50 | 96.8 | 90.8 | 93.7 | 64.9 | 0.8 | 86.9 | – |
| [test/small](test-small.md) | 50 | 86.5 | 80.8 | **83.6** | 64.3 | 9.5 | 71.2 | 57.5 |
| [test_unseen_layout/small](test-unseen-layout-small.md) | 20 | 96.9 | 89.4 | 93.0 | 70.0 | 0.0 | 85.5 | 81.2 |

On `test` the gain is +19.3 F1 (95% interval +11.9 to +26.4) and +13.8 row F1 (+2.5 to +27.1).

## What the gain comes from

| F1 | M4 | + new parser and OCR, old rules | + M5 rules and validation |
|---|--:|--:|--:|
| dev/small | 64.6 | 73.9 | 91.2 |
| test/small | 64.3 | 71.7 | 83.6 |
| test/small, real documents only (36) | 63.5 | 70.0 | 73.5 |
| test/small, real invoices and receipts only (24) | 57.4 | 68.4 | **74.1** |
| test_unseen_layout/small | 70.0 | 78.1 | 93.0 |

**The number to trust is 74.1**, not 83.6: the rules know the labels our own generator prints, so
synthetic documents flatter them.

## `test` was run twice

| F1 | first run | final run |
|---|--:|--:|
| test/small | 84.5 | 83.6 |
| test/small, real invoices and receipts only | 78.3 | 74.1 |
| test_unseen_layout/small | 92.1 | 93.0 |

After the first run, the error analysis on `dev` showed that the parser left out text without saying
so. Fixing that changed the parser output, and one rule was added so that a "RECEIVED" or "PAID"
stamp is not taken for a company name. Both came from `dev`. On `test/small` the score went *down*:
with more text there are more wrong candidates to pick. The fix stays, because a page with missing
text gives no sign that anything is wrong.

As a check, 48 more real `dev` documents (20 SROIE, 20 CORD, 8 Deepform, outside the subsets above)
were parsed with and without the fix: F1 80.6 with it, 80.8 without. 13 documents gained text; two
totals were recovered, one shop name was lost.

## Classifier

| | documents | right type | wrongly split |
|---|--:|--:|--:|
| dev (small + ci) | 80 | 80 | 0 |
| test/small | 50 | 50 | 1 contract, into 3 parts |
| test_unseen_layout/small | 20 | 19 | 0 |

## Limits

- **No LLM number.** There is still no model to run (ADR-0021). `rules.v3` is now the baseline.
- Small samples: 8 documents per real source. One document moves such a slice by several points.
- Field scores use the document type from the label; the classifier is scored on its own above.
- Documents have at most 10 pages. Contracts are scored on few fields and belong to M6.
- About 45% of the documents without any flag still contain an error.
- The real holdout was not used.

What goes wrong and why: [ERROR_ANALYSIS_M5.md](../../../docs/ERROR_ANALYSIS_M5.md).
