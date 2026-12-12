# M4 baseline: rules, no LLM

`rules-baseline` (`rules.v2`). Percent.

| subset | docs | P | R | F1 | hallucination | row F1 |
|---|--:|--:|--:|--:|--:|--:|
| [dev/small](dev-small.md) | 50 | 77.5 | 55.4 | 64.6 | 7.1 | 68.9 |
| [test/small](test-small.md) | 50 | 77.0 | 55.2 | **64.3** | 9.5 | 57.5 |
| [test_unseen_layout/small](test-unseen-layout-small.md) | 20 | 85.8 | 59.2 | 70.0 | 3.6 | 81.2 |

`test` was run twice. The rules were frozen at `rules.v1` before the first run. A code review then
found bugs in them (lost minus signs, whole amounts such as `500`, receipt items after a "TAX
INVOICE" heading) and in the scoring (a value that does not parse counted as "not found").
`rules.v2` with metrics version 2 fixes those. No fix was based on a `test` result, and no field
score changed on any subset.

Read these with the limits in mind:

- **There is no LLM number yet.** The spec's LLM baseline is written but has not run (ADR-0021).
- Small samples: one document moves overall F1 by up to about a point, and slices of 6-8 documents
  by much more. The unseen-layout set is synthetic only and has more clean pages, which is why it
  scores above `test`; it does not show that new layouts are easier.
- Documents have at most 10 pages, document type comes from the label, and CUAD is scored on title
  and governing law only.
- The real holdout was not used.

What goes wrong and why: [ERROR_ANALYSIS_M4.md](../../../docs/ERROR_ANALYSIS_M4.md).
