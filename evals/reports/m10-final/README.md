# M10: final report

Measured without a language model, on a laptop CPU. The repository now holds `rules.v9`, `validate.v4`, `clauses.v2` and
`confidence.v1` (`features.v2`); the `test` numbers are from earlier rules (see [After `test`](#after-test-rulesv7-to-rulesv9)). Percent, field F1 unless said otherwise.
Each number links to the milestone report that measured it.

## The numbers

| slice | M4 baseline | final | from |
|---|--:|--:|---|
| `test/small`, 50 documents of all three types | 64.3 | 84.5 | [M6](../m6-contracts/README.md) |
| invoices · receipts | | 88.0 · 74.4 | [M6](../m6-contracts/README.md) |
| contracts, `test/contracts` (55): fields · clauses | | 80.1 · 69.6 | [M6](../m6-contracts/README.md) |
| real invoices and receipts in `test/small` (24) | 57.4 | 74.1 | [M5](../m5-invoices-receipts/README.md) |
| `test_unseen_layout/small`, 20 invoices of templates never seen | 70.0 | 93.0 | [M5](../m5-invoices-receipts/README.md) |
| `real_holdout`, first exam: 11 broadcast invoices, `rules.v7` | | 54.6 | [below](#the-two-holdout-exams) |
| `real_holdout`, second exam: 12 others, after the fixes, `rules.v8` | | 90.9 | [below](#the-two-holdout-exams) |

**`real_holdout`: 54.6, then 90.9.** Recent invoices of US TV and radio stations, never used for development, checked by
the owner. Two exams, each scored once; see [below](#the-two-holdout-exams). They are one kind of document, so 90.9 is
not a number for invoices in general.

Field confidence ([M7](../m7-confidence-review/README.md)): ECE 3.4 on `test/small`, 4.6 on `test/contracts`, 5.2
on unseen layouts; for receipts alone 15.8 on only 56 fields. No type reaches the bar for accepting a field without
a person (98% right, shown by the lower end of a 95% interval): best on `dev` were invoices 97.2, contracts 95.3,
receipts 91.2. **Review rate 100%, straight-through 0%.**

Questions ([M8](../m8-questions/README.md)): of the given answers 86.3% right; of the unanswerable questions 92.3%
refused; 66.9% of all questions answered right. These are for `fields.v2`. `fields.v3`, made afterwards, also knows
the advertiser. Of the 1,260 `dev` questions it treats 19 differently, all invoice questions about the vendor or customer, and
all 19 now go to the right field. On 15 `dev` broadcast invoices "Who is the advertiser?" was answered in full on 11, cut
short on one and not found on three; before, the question was taken for one about the vendor.

Privacy and security ([M9](../m9-privacy-security/README.md)): the redactor hides 95.4% of the lines with personal
data and 93.0% of names. Of 714 instructions planted in documents, none went unnoticed; of 264 planted wrong values,
108 were taken without a flag (as an invoice would be with a wrong value printed on it).

## The two holdout exams

The first exam scored badly. The mistakes were then fixed, and a second exam was taken on new documents.

| | first exam | second exam |
|---|--:|--:|
| documents | 11 invoices, 11 stations | 12 invoices, 12 other stations |
| rules | `rules.v7` | `rules.v8` |
| values right | 59 of 112 | 120 of 135 |
| **F1** | **54.6** | **90.9** |
| the same without `advertiser_name`, a new field | 54.6 | 90.8 |
| `rules.v7` on the same documents, for comparison | 54.6 | 47.9 |
| a value where the page has none | 18.9% | 0% |
| fields with confidence above 0.9: mean confidence · right | 97.0 · 66.4 | 96.6 · 94.1 |

| values right | first exam | second exam |
|---|--:|--:|
| customer name · address | 1 · 1 of 11 | 12 · 12 of 12 |
| amount due | 1 of 11 | 10 of 12 |
| invoice number | 6 of 11 | 11 of 12 |
| vendor name · address | 7 · 2 of 11 | 10 · 9 of 12 |
| total amount | 11 of 11 | 11 of 12 |
| advertiser | not a field yet | 11 of 12 |

**What was wrong in the first exam.** "Net Amount Due" was read as the subtotal, which made two mistakes on 10 of the 11
invoices. The advertiser was taken for the customer, although an agency is billed. Phone numbers ran into the vendor's
address, and the number of the order was taken for that of the invoice.

**How it was fixed.** On `dev` only, where 16 older invoices have the same layout. On 15 more `dev` invoices, parsed
after the rules were written and compared with the text of the page by whoever wrote the rules, not independently, 98 of 105 values were right at the first
try (`rules.v7`: 36). The code was then frozen and the second exam chosen by a fixed rule: the first invoice of each
station not used before, up to 10 pages, in the random order drawn on 2026-12-11.

**What is still wrong in the second exam** (15 values): four are in a file that holds two invoices and was scored
against the first (without it F1 is 93.4); three are on an invoice with a tax below the net amount; the others are single mistakes.
Two of these were looked at afterwards. The file with two invoices is an effect of the scoring: the pipeline cuts it into two
documents, with the right number and amounts for each. The tax is fixed in `rules.v9`. The score stays 90.9: these
documents are no longer unseen.

**How far to trust it.**

- One kind of document, mostly printed by the same billing software, and the layout the rules were fixed for.
- 23 documents. Results on so few can move by several points by chance.
- The labels are pre-labels of a Gemini model, checked by the owner. In the first exam 15 of 115 were corrected or
  removed. In the second none of 138 were, after the instructions of the pre-labeller were made clearer; mistakes that were
  overlooked would count as truth.
- 15 documents were chosen for the second exam. A daily limit of the pre-labeller stopped after 12, and it was decided
  to go on with those before anything was scored.
- What the labels mean: `total_amount` is the gross total, `amount_due` the net after the agency's commission,
  `customer_name` the billed agency. This was settled while the first exam was being labelled; the rules had been
  written for the advertiser as customer, so part of the first result is this difference. Line items were not checked.

Both sets are used up: from now on they can show mistakes, not measure progress.

## After `test`: `rules.v7` to `rules.v9`

The made-up demo invoices showed two bugs, after every `test` run had been spent:

- an invoice whose customer has no address got the first row of the item table as the address (97% confidence);
- a total printed in a table was flagged `UNGROUNDED` ("evidence does not contain the value") because the table
  cells are joined with " | " and the quote is not.

Both are fixed in `rules.v7` and `validate.v3`, with a test each. On `dev/small` and `dev/ci` not one value changed (F1 90.7 and 92.6 before and
after), so the `test` numbers above should hold for these rules too.

`rules.v8` holds the fixes made after the first holdout exam. Of the 2,501 scored invoice and receipt values of `dev/small` and
`dev/calibration`, two changed, both closer to the label; F1 on `dev/small` and `dev/ci` is still 90.7 and 92.6. The invoice schema is now
`invoice.v2`, with `advertiser_name`, and DeepForm's labels, which name the advertiser, count for that field.

`rules.v9` and `validate.v4` read a tax that is added below an agency's net amount ("Net Amount Due", "State Tax", "Amount
Due"), if the sum is right, and no longer flag such an invoice because subtotal plus tax is not the gross total, if the commission
is printed. No parsed `dev` document has such a tax, so this is tested on made-up invoices and the one from the
second exam. Not one of the 159 parsed `dev` invoices is read differently.

**`test` was not run again** for any of them. The confidence model was refitted on `dev` for each: with `rules.v8` and `rules.v9`,
85.1, 84.1 and 73.5% of the fields of invoices, contracts and receipts are right, ECE 1.7, 3.7 and 6.8.

A test that failed now and then led to a real bug: with a language model and hiding of personal data both on, the first
document had to wait for the name finder to load, and on a slow machine it could run into a time limit and fail for
good. Loading now has its own time.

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
- **Broadcast invoices**: the exams score a file with two invoices as one document. Only one real invoice with a tax below
  the net amount has been seen.
- **English only.** Other languages stop with `failed_unsupported_language`.
- **Planted wrong values** are not found unless the arithmetic or a date check catches them.
- **Questions**: a third of the answerable questions get no right answer (66.9% right overall); an answer is always
  a quote, so a question that needs a calculation cannot be answered.
- **One machine.** Compose, not Kubernetes; no high availability. Postgres is the queue (fine for this scale).
- **Encryption at rest** is left to the disk; TLS is left to a proxy in front.

## Edge cases

Each of the 48 edge cases in our register now has a test, or is an accepted risk with its reason (one: documents in a
model's training data; no language model was scored on the holdout). Added in M10: many uploads at once (load test),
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
