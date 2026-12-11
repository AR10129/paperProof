"""UCSF Industry Documents Library scraper.

Metadata: the library's public Solr index (metadata.idl.ucsf.edu, documented at
github.com/industrydocuments/industrydocuments.github.io); PDFs: the library's AWS Open Data
bucket `ucsf-idl-dataset` (registry.opendata.aws/idl). Only NON-tobacco industries: FUNSD and
RVL-CDIP derive from the tobacco collections, so this keeps collection-level separation.
Terms: https://www.industrydocuments.ucsf.edu/about-idl/copyright/ (research / fair use; files
are kept local and never redistributed).
"""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from ppdata import paths
from ppdata.hashing import sha256_file
from ppdata.http import FetchError, PoliteClient
from ppdata.scrapers.common import Candidate, holdout_files_dir

SOLR = "https://metadata.idl.ucsf.edu/solr/ltdl3/query"
BUCKET = "https://ucsf-idl-dataset.s3.us-east-1.amazonaws.com"
TERMS = (
    "UCSF Industry Documents Library; research/fair use per "
    "https://www.industrydocuments.ucsf.edu/about-idl/copyright/ ; not redistributed"
)
QUERIES = {
    "invoice": '(type:invoice OR type:"purchase order") AND NOT industry:tobacco AND pages:[1 TO 8]',
    "contract": "(type:contract OR type:agreement) AND NOT industry:tobacco AND pages:[1 TO 12]",
}
MAX_PER_COLLECTION = 3
FIELDS = ("id", "type", "pages", "documentdate", "collection", "industry", "title", "availability")


def pdf_url(doc_id: str) -> str:
    d = doc_id.lower()
    return f"{BUCKET}/{d[0]}/{d[1]}/{d[2]}/{d[3]}/{d}/{d}.pdf"


def search(client: PoliteClient, q: str) -> Iterator[dict[str, Any]]:
    """All docs for a query, via cursorMark paging (the server returns 100 per page)."""
    cursor = "*"
    while True:
        data = client.get(SOLR, params={"q": q, "wt": "json", "sort": "id asc", "cursorMark": cursor}).json()
        yield from data["response"]["docs"]
        nxt = data.get("nextCursorMark")
        if not nxt or nxt == cursor:
            return
        cursor = nxt


def _collection(doc: dict[str, Any]) -> str:
    cols = doc.get("collection") or ["unknown"]
    return str(cols[0] if isinstance(cols, list) else cols)


def scrape(
    client: PoliteClient, targets: dict[str, int], seed: int, existing: dict[str, Candidate]
) -> Iterator[Candidate]:
    rng = random.Random(seed)
    client.per_host_interval.setdefault("ucsf-idl-dataset.s3.us-east-1.amazonaws.com", 0.5)
    per_collection: dict[str, int] = defaultdict(int)
    for c in existing.values():
        if c.source == "ucsf":
            per_collection[c.group] += 1
    out_dir = holdout_files_dir() / "ucsf"
    for hint, q in QUERIES.items():
        have = sum(1 for c in existing.values() if c.source == "ucsf" and c.doc_type_hint == hint)
        docs = [
            d
            for d in search(client, q)
            if "public" in [str(a).lower() for a in d.get("availability", [])] or not d.get("availability")
        ]
        rng.shuffle(docs)
        for d in docs:
            if have >= targets.get(hint, 0):
                break
            cand_id = f"ucsf:{d['id'].lower()}"
            col = _collection(d)
            if cand_id in existing or per_collection[col] >= MAX_PER_COLLECTION:
                continue
            url = pdf_url(d["id"])
            dest = out_dir / f"{d['id'].lower()}.pdf"
            try:
                client.get(url, dest=dest)
            except FetchError as e:
                print(f"ucsf {d['id']}: {e}")
                continue
            if dest.read_bytes()[:5] != b"%PDF-":
                dest.unlink()
                continue
            per_collection[col] += 1
            have += 1
            yield Candidate(
                cand_id=cand_id,
                source="ucsf",
                url=url,
                retrieved_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                sha256=sha256_file(dest),
                bytes=dest.stat().st_size,
                file_path=paths.rel(dest),
                doc_type_hint=hint,
                group=col,
                published=d.get("documentdate"),
                terms=TERMS,
                meta={k: d.get(k) for k in FIELDS},
            )
