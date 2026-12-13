# M6: contracts

`pipeline`: `rules.v4`, clause models and validation, no LLM. Percent. Metrics version 3.
Value fields are title, parties, governing law, dates, term and renewal notice. Clauses are 18 CUAD
types, scored apart.

| subset | docs | pages | F1 | hallucination | clause is there | right sentence |
|---|--:|--:|--:|--:|--:|--:|
| [dev/contracts](dev-contracts.md) | 32 | 320 | 76.3 | 8.0 | 81.8 | 70.2 |
| [**test/contracts**](test-contracts.md) | 55 | 762 | **79.5** | 5.8 | **80.3** | **70.0** |

`test` was run once, with everything frozen. It is not below `dev`, so the rules do not just fit
what they were written on.

## Against M5

The M5 rules on the same 55 contracts, scored the same way: **67.4 → 79.5**.

| F1 on test/contracts | labelled | M5 | M6 |
|---|--:|--:|--:|
| governing law | 47 | 87.4 | 97.8 |
| title | 40 | 76.3 | 83.5 |
| effective date | 44 | 61.5 | 77.3 |
| parties | 55 | 63.5 | 74.6 |
| renewal notice | 6 | (none) | 66.7 |
| term | 7 | 35.3 | 66.7 |
| expiration date | 7 | 50.0 | 54.5 |
| contracts wrongly cut in pieces | 55 | 10 | 4 |

## Clauses on `test`

"There" asks only whether the contract has such a clause. "Sentence" also needs a quote that overlaps
what the CUAD annotators marked.

| clause | labelled | there | sentence | missed | invented (of absent) |
|---|--:|--:|--:|--:|--:|
| audit rights | 20 | 95.0 | 95.0 | 1 | 1 of 20 |
| insurance | 13 | 100.0 | 92.3 | 0 | 0 of 27 |
| assignment | 32 | 96.9 | 87.5 | 1 | 1 of 8 |
| licence grant | 21 | 90.0 | 85.0 | 3 | 1 of 19 |
| liability cap | 23 | 90.9 | 81.8 | 3 | 1 of 17 |
| renewal term | 18 | 78.8 | 78.8 | 5 | 2 of 22 |
| change of control | 8 | 69.6 | 60.9 | 0 | 7 of 32 |
| exclusivity | 13 | 66.7 | 60.0 | 3 | 7 of 27 |
| termination for convenience | 9 | 54.5 | 54.5 | 3 | 7 of 31 |
| IP assignment | 11 | 60.0 | 50.0 | 5 | 3 of 29 |
| revenue share | 15 | 58.8 | 47.1 | 5 | 9 of 25 |
| non-compete | 9 | 80.0 | 40.0 | 1 | 3 of 31 |
| minimum commitment | 14 | 68.4 | 36.8 | 1 | 11 of 26 |

Covenant not to sue, right of first refusal, uncapped liability, warranty and no-solicit have 8
labels or fewer on `test`: too few to judge. See the [full table](test-contracts.md).

**Usable with a quick check:** audit, insurance, assignment, licence, liability cap, governing law.
**Not yet:** minimum commitment, revenue share, IP assignment, termination for convenience. They
send a reader to the wrong place about half the time.

The training cross-validation promised 0.84 and 0.73; it is slightly optimistic, because the
thresholds were chosen on the same folds.

## Flags

`NO_LIABILITY_CAP` is the one that labels can check: on the 40 CUAD contracts it was raised 19 times, 16 of
them rightly. It is raised on nearly every NDA, where a cap is unusual; that is true but not news.
The amendment flags were checked by tests and by reading the few `dev` files that have amendments.
There are too few in the data for a number.

## Other documents

| F1 | M5 | now |
|---|--:|--:|
| [test/small](test-small.md), invoices | 88.0 | 88.0 |
| [test/small](test-small.md), receipts | 74.4 | 74.4 |
| [test_unseen_layout/small](test-unseen-layout-small.md) | 93.0 | 93.0 |
| [dev/small](dev-small.md), all | 91.2 | 90.8 |
| [dev/ci](dev-ci.md), all | 93.7 | 92.6 |

The two `dev` totals fall because CUAD contracts are now scored on six value fields instead of two.

## Limits

- **No LLM number.** Reading a contract section by section with a model is built and tested with
  recorded answers only. No model was run.
- **"Not found" does not mean "not in the contract"**: 36 of 230 labelled clauses were missed.
- 4 of 55 `test` contracts are still cut in pieces. Which pages cause it was not looked at, because
  that would be tuning on `test`.
- These numbers are for `rules.v4`. `rules.v5` fixes one bug found in the smoke test afterwards: the
  title or date of an amendment was used when the agreement's own could not be read
  ([ADR-0023](../../../docs/adr/0023-m6-contracts.md)). `test` was not run again; on `dev/contracts`
  and `dev/small` every result stayed the same.
- Contracts have at most 60 pages here. Longer ones are tested only with made-up text.
- Three small samples hide behind the totals: dates of expiry, terms and renewal notices have 6 or 7
  labels each.
- 21 unscored `test` contracts were seen by mistake during development; see the
  [error analysis](../../../docs/ERROR_ANALYSIS_M6.md#a-leak-from-test-and-what-it-affects).
- The real holdout was not used.
