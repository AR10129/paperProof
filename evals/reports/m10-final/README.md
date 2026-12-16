# M10: final report

Everything here was measured with what is in this repository: `rules.v7`, `validate.v3`, `clauses.v2`,
`confidence.v1` (`features.v2`), no language model, a laptop CPU. Percent, field F1 unless said otherwise.
Each number links to the milestone report that measured it.

## The numbers

| slice | M4 baseline | final | from |
|---|--:|--:|---|
| `test/small`, 50 documents of all three types | 64.3 | 84.5 | [M6](../m6-contracts/README.md) |
| invoices · receipts | | 88.0 · 74.4 | [M6](../m6-contracts/README.md) |
| contracts, `test/contracts` (55): fields · clauses | | 80.1 · 69.6 | [M6](../m6-contracts/README.md) |
| real invoices and receipts in `test/small` (24) | 57.4 | 74.1 | [M5](../m5-invoices-receipts/README.md) |
| `test_unseen_layout/small`, 20 invoices of templates never seen | 70.0 | 93.0 | [M5](../m5-invoices-receipts/README.md) |
| `real_holdout`, owner-verified | | not scored yet | below |

**`real_holdout`.** Not scored yet. 12 recent FCC documents (11 invoices, 1 other) are pre-labelled by a model of
another family and wait for the owner to check them; only checked labels count (`data/real_holdout/README.md`).
When they are checked they will be scored once, with the rules as they are, and reported as a result on only 12
documents. Until then, the best guide to real documents is the 74.1 F1 on the 24 real invoices and receipts in
`test/small`.

Field confidence ([M7](../m7-confidence-review/README.md)): ECE 3.4 on `test/small`, 4.6 on `test/contracts`, 5.2
on unseen layouts; for receipts alone 15.8 on only 56 fields. No type reaches the bar for accepting a field without
a person (98% right, shown by the lower end of a 95% interval): best on `dev` were invoices 97.6, contracts 95.3,
receipts 91.2. **Review rate 100%, straight-through 0%.**

Questions ([M8](../m8-questions/README.md)): of the given answers 86.3% right; of the unanswerable questions 92.3%
refused; 66.9% of all questions answered right.

Privacy and security ([M9](../m9-privacy-security/README.md)): the redactor hides 95.4% of the lines with personal
data and 93.0% of names. Of 714 instructions planted in documents, none went unnoticed; of 264 planted wrong values,
108 were taken without a flag (as an invoice would be with a wrong value printed on it).

## After `test`: `rules.v7`, `validate.v3`

The made-up demo invoices showed two bugs, after every `test` run had been spent:

- an invoice whose customer has no address got the first row of the item table as the address (97% confidence);
- a total printed in a table was flagged `UNGROUNDED` ("evidence does not contain the value") because the table
  cells are joined with " | " and the quote is not.

Both are fixed, with a test each. On `dev/small` and `dev/ci` not one value changed (F1 90.7 and 92.6 before and
after), so the `test` numbers above stand for these rules too. **`test` was not run again.** The confidence model
was refitted on `dev` for the new rule version: right fields 85.0, 84.1, 73.5 for invoices, contracts, receipts as
before; ECE on `dev` 2.5, 3.7, 6.8.

## Cost and speed

**$0 a document.** No paid service is called; a language model is optional and off. On one laptop
(4 cores, 8 GB, no GPU, 2 workers):

| `scripts/load_test.py` | uploads | upload (p50 · p95) | upload to result (p50 · p95) | pages/min | lost |
|---|--:|--:|--:|--:|--:|
| 20 clients at once, 100 one-page invoices | 100 in 56 s | 2.2 s · 3.3 s | 16.2 min · 16.5 min | 5.0 | 0 |
| one by one, 5 ten-page invoices | | 2.3 s · 2.4 s | 79 s · 125 s | 6.3 | 0 |

In the burst the clients were told to wait 185 times (154 × 429, too many requests a minute; 31 × 503, too many uploads
in progress at once) and every file still arrived. All 100 documents reached review; none failed. With one worker the documents
simply queue: time to result is how long the queue is, not how long a document takes. Time per stage in the burst
(p50 · p95): preflight 0.17 s · 1.8 s, parse 6.9 s · 26 s, classify, extract, validate and score each under 0.15 s.
More workers (about 1.5 GB each) would shorten the queue; a single 10-page document still takes over a minute, since its pages are parsed one after another.

Parsing is nearly all the time: Docling took 10 s a page on average (p95 16 s, peak memory 1.5 GB) on the
50 generated documents of the [parser bake-off](../m2-parser-bakeoff/REPORT.md); extraction takes milliseconds.
More workers parse more pages at once, as long as there is memory for them.

## Known limitations

- **No field is accepted without a person.** See above. More labelled documents per type would tighten the
  intervals; receipts also need better extraction.
- **Real documents are harder than our numbers suggest.** Generated documents flatter the rules (89.4 F1 against
  74.1 for real invoices and receipts). Weakest: CORD receipts 58.3, DeepForm broadcast invoices 73.3,
  Kleister contracts 76.9.
- **Contracts.** A clause in unusual words is missed about a third of the time (clause F1 69.6). Seen in the demo: a
  liability cap read as uncapped (confidence 0.61) and a non-compete in an NDA not found.
- **Line items** (row F1 71.2 on `test/small`).
- **English only.** Other languages stop with `failed_unsupported_language`.
- **Planted wrong values** are not found unless the arithmetic or a date check catches them.
- **Questions**: a third of the answerable questions get no right answer (66.9% right overall); an answer is always
  a quote, so a question that needs a calculation cannot be answered.
- **One machine.** Compose, not Kubernetes; no high availability. Postgres is the queue (fine for this scale).
- **Encryption at rest** is left to the disk; TLS is left to a proxy in front.

## Edge cases

Each of the 48 edge cases in our register now has a test, or is an accepted risk with its reason (one: documents in a
model's training data; no hosted model was scored on the holdout). Added in M10: many uploads at once (load test),
a worker that dies or a queue that stops (alerts `WorkerDied`, `QueueNotMoving`, `JobsFailing`; stuck jobs were
already requeued since M1), spending on models (alert `SpendingOnModels`, cost on the dashboard), and spreadsheet
formulas in exported values (a CSV cell that starts with `= + - @` gets a `'` in front).

## What next

1. Label more real documents, especially receipts and contracts, and train the extractors on them rather than on
   generated ones.
2. A second reader for receipts (a small layout model) and a contract model for clauses.
3. Then fit confidence again: more labelled fields narrow the interval that keeps every type from being accepted
   without a person.
4. Editable line items in the review screen; a browser test of the review flow.
