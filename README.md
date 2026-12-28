# paperProof

**Turns invoices, receipts and contracts into structured data you can check: every value links to its place on the
page, carries a calibrated confidence, and goes to a person when it needs one.**

[**Live demo: try it with your own PDF**](https://ar10129.github.io/paperProof/) · [Evaluation report](evals/reports/final/README.md) ·
[Demo tour](demo/README.md) · [API](api/README.md)

[![Watch the one-minute video of paperProof on YouTube](web/demo/video-card.webp)](https://youtu.be/di9D2ulXoPE)

![CI](https://github.com/AR10129/paperProof/actions/workflows/ci.yml/badge.svg)

## What it does

- **Reads** PDFs, scans, phone photos and DOCX: orientation, deskew, OCR, layout and tables.
- **Classifies and splits** files that hold several documents.
- **Extracts** fields, line items and contract clauses, each with the text it was read from.
- **Validates** arithmetic, dates and evidence, and flags risks and text that tries to instruct a model.
- **Scores** every field with a calibrated confidence and routes it to review.
- **Answers questions** with a quote and its place on the page, or says that the documents do not contain the answer.
- **Delivers** results as JSON, CSV or signed webhooks.

It runs on a CPU at no cost per document. A language model, hosted or your own, is optional.

**In the live demo** the same Python code runs inside your browser, as WebAssembly, so the file never leaves your
computer. It takes PDFs with a text layer, up to 40 pages. On 174 development files that have one, it scores the same as
the server's reader: 88.5 against 88.3 F1. Scans, photos and questions about your own files need the full system below.

## Architecture

```mermaid
flowchart LR
  U[Browser / API client] -->|upload, review, ask| C[Caddy]
  C --> A[Go API]
  A -->|files| S[(S3 storage)]
  A -->|rows, job queue| P[(Postgres + pgvector)]
  W[Python worker] -->|claims jobs| P
  W --> S
  W -->|sandboxed parsing| X[Docling, Tesseract,<br>LibreOffice]
  W -.->|optional| L[egress proxy] -.-> M[language model]
  A -->|signed webhooks| H[your system]
  A & W -->|OpenTelemetry| O[Jaeger, Prometheus, Grafana]
```

Each document passes through `preflight → parse → classify → extract → validate → score → review`. Every stage is an
idempotent job in Postgres, retried with backoff. Tenants are separated by row-level security, and files are parsed in a
container without internet access.

| | |
|---|---|
| **AI** | Docling (layout, tables), OCR, page classifier, rule and linear-model extraction, bge-small embeddings, MiniLM reranker and reader, calibrated confidence |
| **Backend** | Go, Python 3.12, Postgres with pgvector, S3 |
| **Frontend** | React, TypeScript; Pyodide and pdf.js in the live demo |
| **Operations** | Docker Compose, GitHub Actions, OpenTelemetry, Prometheus, Grafana |

## Results

Field F1 in percent. `test` was scored once per milestone, with the code frozen.

| | first version | now |
|---|--:|--:|
| All documents (`test`) | 64.3 | **84.5** |
| Invoice templates never seen before | 70.0 | **93.0** |
| Real invoices and receipts only (24) | 57.4 | **74.1** |
| Unseen invoices of TV and radio stations, checked by hand | 54.6 | **90.9** |

| | |
|---|--:|
| Invoices · contracts · receipts (`test`) | 88.0 · 80.1 · 74.4 |
| Values given although the page has none | 4.0% |
| Questions: answers that are right · unanswerable ones refused | 86.3% · 92.3% |
| Planted instructions that went unnoticed | 0 of 714 |

The two station scores are from different sets, 11 and then 12 invoices of much the same layout, with fixes in between.

**Limitations.** Receipts are the weakest type, and one contract clause in three is missed. No document type yet reaches
the bar for acceptance without a person (98% right, with 95% certainty), so every document is reviewed. English
only. [All numbers, methods and caveats](evals/reports/final/README.md).

## Run it

Needs Docker with Compose v2 and 8 GB of memory. The first build takes 15-30 minutes.

```bash
make demo    # builds and starts everything, reads six made-up documents, prints a login
```

Then open http://localhost:8000. It also runs in a [Codespace](https://codespaces.new/AR10129/paperProof).
For your own documents, use `make up`, then `make seed` for an API key or `make user` for a login.

```bash
curl -H "Authorization: Bearer $KEY" -F file=@invoice.pdf http://localhost:8000/v1/documents
curl -H "Authorization: Bearer $KEY" http://localhost:8000/v1/documents/doc_.../result
```

The [API guide](api/README.md) covers review, questions, webhooks and running without `make`.

## Privacy

By default nothing leaves your machines, and no document is used for training. Documents are deleted after 30 days or on
request. If you connect a language model, personal data can be hidden first, or processing kept on your own hardware.
Before exposing the server to a network, put TLS in front and use an encrypted disk.

## Develop

Go 1.26, Python 3.12 with [uv](https://docs.astral.sh/uv/), Node 22.

```bash
make test         # Go and Python tests
make lint
make eval-gate    # the accuracy check that CI runs
```

| | |
|---|---|
| `api/` | Go API and operator CLI |
| `worker/` | Python pipeline, with the evaluation harness in `ppeval/` |
| `web/` | React app and demo page |
| `data/`, `evals/` | dataset tools, evaluation sets and reports |
| `schemas/`, `migrations/`, `prompts/` | contracts between the services |
| `deploy/` | Compose, Dockerfiles, dashboards and alerts |

## License

The code is under the [MIT License](LICENSE). Libraries, models and datasets keep their own terms: the worker uses
[PyMuPDF](https://pymupdf.readthedocs.io), which is AGPL-3.0 or commercial, so check that before you distribute or host
the full version. The clause models are trained on [CUAD](https://zenodo.org/records/4595826) (CC BY 4.0, The Atticus
Project). See [data and model licenses](data/LICENSES.md).
