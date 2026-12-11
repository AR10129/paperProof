"""SROIE (ICDAR 2019) — scanned Malaysian receipts: company, date, address, total."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from ppdata import paths
from ppdata.cases import EvalCase
from ppdata.datasets.common import Artifact, fetch
from ppdata.datasets.convert_util import decimal_amount, iso_date
from ppdata.datasets.hf_parquet import hf_url, image_ext, rows
from ppdata.hashing import sha256_bytes
from ppdata.http import PoliteClient

SOURCE = "sroie"
LICENSE = "research use (ICDAR 2019 competition data; HF mirror jsdnrs/ICDAR2019-SROIE states CC BY 4.0)"
REPO = "jsdnrs/ICDAR2019-SROIE"
FILES = {"train": "data/train-00000-of-00001.parquet", "test": "data/test-00000-of-00001.parquet"}
ARTIFACTS = [
    Artifact(f"sroie/{split}.parquet", hf_url(REPO, f), approx_bytes=250_000_000)
    for split, f in FILES.items()
]


def download(client: PoliteClient, manifest: dict[str, Any]) -> None:
    for a in ARTIFACTS:
        fetch(a, client, manifest)


def ground_truth(ent: dict[str, Any]) -> dict[str, Any]:
    gt: dict[str, Any] = {}
    if c := (ent.get("company") or "").strip():
        gt["merchant_name"] = c
    if a := (ent.get("address") or "").strip():
        gt["merchant_address"] = a
    raw_date = (ent.get("date") or "").strip()
    if d := iso_date(raw_date, dayfirst=True):
        gt["date"] = d
    elif raw_date:
        gt["extra"] = {"date_raw": raw_date}
    if t := decimal_amount(ent.get("total")):
        gt["total_amount"] = {"amount": t, "currency": "MYR"}
    return gt


def convert() -> Iterator[EvalCase]:
    out = paths.raw_dir() / "sroie" / "images"
    out.mkdir(parents=True, exist_ok=True)
    for official in FILES:
        for row in rows(paths.raw_dir() / "sroie" / f"{official}.parquet"):
            data = row["image"]["bytes"]
            key = str(row["key"])
            img = out / f"{official}_{key}.{image_ext(data)}"
            if not img.exists():
                img.write_bytes(data)
            yield EvalCase(
                doc_id=f"{SOURCE}:{official}_{key}",
                source=SOURCE,
                doc_type="receipt",
                file_path=paths.rel(img),
                sha256=sha256_bytes(data),
                ground_truth=ground_truth(row.get("entities") or {}),
                gt_quality="gold",
                split="dev",
                meta={"page_kind": "scanned", "pages": 1, "official_split": official, "license": LICENSE},
            )
