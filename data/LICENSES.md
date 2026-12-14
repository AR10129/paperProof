# Dataset licenses and terms

Raw data is never committed (`data/raw/`, `data/cases/`, `data/real_holdout/files/` are
gitignored). Checksums of every downloaded artifact are pinned in
`manifests/downloads.v1.json`. Respect each dataset's terms; anything marked
research-only stays out of commercial use and out of the public demo.

| Dataset | Source | License / terms | Use here | Restrictions |
|---|---|---|---|---|
| FUNSD | guillaumejaume.github.io/FUNSD | No explicit license; research use, cite Jaume et al. 2019. Derived from RVL-CDIP (IIT-CDIP / tobacco litigation documents). | forms, noisy scans (dev/test) | research only; not in demo |
| CORD v2 | huggingface.co/datasets/naver-clova-ix/cord-v2 | CC BY 4.0 | receipts (dev/test) | attribution |
| SROIE | huggingface.co/datasets/jsdnrs/ICDAR2019-SROIE (mirror of ICDAR 2019 SROIE) | Mirror states CC BY 4.0; original released for the ICDAR 2019 competition (research). | receipts (dev/test) | treat as research only |
| CUAD v1 | zenodo.org/records/4595826 | CC BY 4.0 (The Atticus Project) | contract clauses (dev/test); the clause models in `worker/paperproof_worker/extract/clauses.v2.json` are trained on it | attribution |
| Kleister-NDA | github.com/applicaai/kleister-nda | No explicit license in the repository; documents are public SEC EDGAR filings. | long contracts (dev/test) | research only |
| Deepform 2020 | github.com/project-deepform/deepform (MIT code; labels) + PDFs from the project's public S3 sample | FCC public inspection files are public records; labels from Project Deepform. | FCC invoices/orders (dev/test) | attribution |
| DocILE | docile.rossum.ai | Research license, registration required | not downloaded (manual) | check commercial terms before use |
| RVL-CDIP | — | — | skipped (size) | — |
| Synthetic | ours (`ppdata synth`) | ours | dev/test/test_unseen_layout | none |

## Models in the worker image (Q&A)

Not in the repository: the image build downloads fixed revisions and checks their SHA-256
(`worker/paperproof_worker/tools/fetch_qa_models.py`).

| Model | Source | License | Use |
|---|---|---|---|
| bge-small-en-v1.5 | huggingface.co/BAAI/bge-small-en-v1.5 | MIT | embeddings |
| ms-marco-MiniLM-L6-v2 | huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2 | Apache 2.0 | reranker |
| minilm-uncased-squad2 | huggingface.co/deepset/minilm-uncased-squad2 | CC BY 4.0 (deepset) | reads the answer in a passage; attribution |

## Real holdout sources

| Source | Access | Terms |
|---|---|---|
| FCC Public Inspection Files | publicfiles.fcc.gov documented JSON API | Public records; API terms at fcc.gov/developer/api-terms-of-service (attribute the FCC). No robots.txt. |
| UCSF Industry Documents Library | metadata: metadata.idl.ucsf.edu Solr; files: AWS Open Data bucket `ucsf-idl-dataset` | Documents may still be copyrighted by their creators; use for research under fair use (industrydocuments.ucsf.edu/about-idl/copyright/). Kept local, never redistributed. |

Personal data in holdout documents (names, phone numbers, signatures) must be redacted
before any document appears in the demo, screenshots or video (spec §5.3, Privacy).
