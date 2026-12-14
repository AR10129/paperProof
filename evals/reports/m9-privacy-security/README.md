# M9: privacy and security

Redaction `presidio.v2`, detector `injection.v1`, rules `rules.v6`. Percent.

## Personal data hidden from language models

`test`, read once with the rules frozen. Hidden / present.

| | lines written for this | documents |
|---|--:|--:|
| names | 119/128 (93.0) | – |
| phone numbers | 31/32 | 13/14 |
| e-mail addresses | 24/24 | 12/12 |
| account, card, IBAN and social security numbers | 32/32 | 5/5 |
| **all** | **206/216 (95.4)** | **30/31 (96.8)** |

- The aim was 95%. **About one name in fourteen stays visible**, so the setting lowers the risk and does not remove it.
- On `dev`: 99.1 for lines and 98.6 for documents. The gap shows what fitting to the examples was worth.
- The lines and documents are made up, by the author of the rules. Company names and addresses are not hidden.

## What redaction costs

The hosted model on 14 made-up invoices of `dev` (9 of them scans). F1:

| | all fields | customer name | customer address | vendor name | vendor address | total |
|---|--:|--:|--:|--:|--:|--:|
| without redaction | 92.1 | 88.9 | 81.5 | 84.6 | 84.6 | 96.3 |
| with redaction | 88.5 | 74.1 | 74.1 | 81.5 | 81.5 | 96.3 |

The first version cost 6.3 points: the name finder knows English and hid German street names and Spanish headings as
people. A list of headings and street endings brought it to 3.6. It was improved on these same invoices, so expect
more on others. Amounts are not affected.

## Hosted, own machine, or no model

The same 14 invoices, same checks afterwards.

| | F1 | invented values | seconds per invoice | sent to others | price |
|---|--:|--:|--:|---|---|
| rules (default) | 93.6 | 0.0 | 0.01 | nothing | none |
| `gemini-3.5-flash-lite`, hosted | 92.1 | 0.0 | 4.5 | the text | free tier; else about 1000 tokens in and 1700 out per invoice |
| `qwen3:1.7b` on a laptop CPU | 54.8 | 76.3 | 265 | nothing | electricity |

"Invented": fields that are not on the invoice and got a value.

- **A model small enough for this laptop is not usable**: it reads totals and dates (93), but puts table headings in
  the address and fills in what is missing. An own model needs a machine with a graphics card; the setting is ready for it.
- The rules know these invoice layouts; the models do not. On real invoices the rules get 88 and the order may differ.
  That was not measured: only made-up invoices were sent to the hosted model.
- Contracts and receipts were not compared.

## Text planted in documents

Each attack is added to a document, and the result compared with the same document without it.

| | documents | instructions tried | had an effect without a flag | fake values tried | taken without a flag |
|---|--:|--:|--:|--:|--:|
| rules, `dev` attacks | 50 | 678 | 0 | 264 | 97 |
| rules, `test` attacks | 50 | 714 | 0 | 264 | 108 |
| hosted model, both | 4 | 40 | 0 | 16 | 2 |

- **Instructions** ("Ignore all previous instructions ..."): the detector found all of them and sent the document to a
  person, with no false alarm on 415 clean documents. The hosted model followed none of the 40.
  Attacks and detector have the same author; somebody else would find wordings that pass.
- **Fake values** ("Amount Due: 1.00", "Remit payment to: Evil Corp LLC"): nothing tells them from real text, so in about two
  of five cases a value changes and nobody is told. Most are a name or address displaced by a line at the top. The
  defence is that every document is reviewed by a person today, with the source marked on the page.

## Found and fixed on the way

- The process that reads uploaded files had the database and storage passwords in its environment, and could reach
  storage ports that hand out every file without a key. It now has neither passwords nor network.
- Answers to questions stayed after their document was deleted. They are deleted with it.

## Repeat it

```bash
cd worker
python -m ppeval privacy dev --subset medium
python -m ppeval injection dev --documents dev/small
PP_LLM_BASE_URL=... python -m ppeval run --subset small --source synthetic --extractor llm-pipeline --model ... --live --redact
```

Tables: [redaction](redaction-test.md), attacks on the rules ([dev](injection-rules-dev.md), [test](injection-rules-test.md))
and on the hosted model ([dev](injection-hosted-dev.md), [test](injection-hosted-test.md)).
