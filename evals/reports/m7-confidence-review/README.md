# M7: confidence and review

`rules.v6`, `clauses.v2`, `confidence.v1` with `features.v2`, no LLM. Percent. Decisions are in
[ADR-0024](../../../docs/adr/0024-m7-confidence-review.md), causes in the
[error analysis](../../../docs/ERROR_ANALYSIS_M7.md).

## Result: nothing is accepted without a person yet

The target is that at least 98% of the accepted fields are right, shown by the lower end of a 95% interval,
not by the point estimate. No document type reaches it on the data the threshold is chosen on:

| `dev`, held out | fields | right | ECE | best lower bound | at that point: accepted | right |
|---|--:|--:|--:|--:|--:|--:|
| invoice | 972 | 85.0 | 2.1 | 97.6 | 546 (56%) | 98.9 |
| contract | 712 | 84.1 | 3.7 | 95.3 | 184 (26%) | 98.4 |
| receipt | 573 | 73.5 | 6.8 | 91.2 | 143 (25%) | 95.8 |

So the stored thresholds are empty, the review rate is 100% and straight-through is 0%. Every field comes with a
confidence, and a tenant can set a threshold of its own. All points are in
[review-curve.csv](review-curve.csv).

## `test`, run once with everything frozen

| | docs | fields | right | ECE |
|---|--:|--:|--:|--:|
| test/small | 50 | 448 | 84.8 | 3.4 |
| of it invoices | 22 | 226 | 87.6 | 3.0 |
| of it receipts | 16 | 56 | 75.0 | 15.8 |
| test/contracts | 55 | 1012 | 82.7 | 4.6 |
| test_unseen_layout/small (invoices) | 20 | 300 | 91.3 | 5.2 |

The target for ECE was at most 5%. Invoices and contracts are at or near it. Receipts are not: 56 fields are too
few to say how far off they are, but on `dev` they were over it as well.

**What if** the best `dev` point of each type had been the threshold? The points were fixed before the run:

| | threshold | accepted | right | lower bound |
|---|--:|--:|--:|--:|
| invoices, test/small | 0.9495 | 121 of 226 | 121 (100) | 96.9 |
| invoices, unseen layouts | 0.9495 | 195 of 300 | 195 (100) | 98.1 |
| contracts, test/contracts | 0.9568 | 193 of 1012 | 185 (95.9) | 92.0 |
| receipts, test/small | 0.9177 | 17 of 56 | 15 (88.2) | 65.7 |

- **Invoices would have done well, and the threshold stays empty all the same.** Choosing it because of
  `test` would make `test` worthless, and nearly all of these invoices are synthetic.
- **Contracts and receipts show why the strict rule is right.** 98.4% and 95.8% on `dev` became 95.9% and 88.2%.

12 of the 55 contracts in test/contracts are also the contracts of test/small.

## Extraction

The clause models were trained again without the contracts the confidence is fitted on (a leak, see the
error analysis). Nothing else in extraction changed.

| F1 | M6 | M7 |
|---|--:|--:|
| test/small | 84.5 | 84.5 |
| test/contracts, fields | 79.5 | 80.1 |
| test/contracts, clauses | 70.0 | 69.6 |
| test_unseen_layout/small | 93.0 | 93.0 |
| dev/contracts, fields | 76.3 | 76.4 |
| dev/contracts, clauses | 70.2 | 71.2 |

## Files

- [confidence-dev.md](confidence-dev.md), [confidence-test.md](confidence-test.md): calibration by type, source and page kind.
  `dev/calibration` there includes the documents the model was fitted on; the table above does not.
- Extraction: [dev-ci](dev-ci.md), [dev-small](dev-small.md), [dev-contracts](dev-contracts.md), [test-small](test-small.md),
  [test-contracts](test-contracts.md), [test-unseen-layout-small](test-unseen-layout-small.md).

Reproduce: `ppeval clauses` (needs scikit-learn), `ppeval confidence --fit --curve`, `ppeval confidence test/small`.
