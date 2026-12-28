"""Deepform 2020 — 1,000 labeled FCC political-ad invoices/orders. https://github.com/project-deepform/deepform"""

from __future__ import annotations

import csv
from collections.abc import Iterator
from typing import Any

from ppdata import paths
from ppdata.cases import EvalCase
from ppdata.datasets.common import Artifact, fetch
from ppdata.datasets.convert_util import decimal_amount, iso_date
from ppdata.hashing import sha256_file
from ppdata.http import FetchError, PoliteClient

SOURCE = "deepform"
LICENSE = "FCC public inspection file records (public); labels: Project Deepform (MIT repo)"
BASE = "https://raw.githubusercontent.com/project-deepform/deepform/master/data/"
ARTIFACTS = [
    Artifact(
        "deepform/fcc-data-2020-labeled-manifest.csv",
        BASE + "fcc-data-2020-labeled-manifest.csv",
        approx_bytes=250_000,
    ),
    Artifact("deepform/2020_manifest.csv", BASE + "2020_manifest.csv", approx_bytes=13_100_000),
]
PDF_HOST = "fcc-updated-sample-2020.s3.us-east-2.amazonaws.com"


def labeled_rows() -> list[dict[str, str]]:
    with (paths.raw_dir() / ARTIFACTS[0].key).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def callsigns() -> dict[str, str]:
    """file_id -> station callsign, from the full 2020 manifest (for source-level separation)."""
    out: dict[str, str] = {}
    csv.field_size_limit(2**31 - 1)  # the manifest carries full OCR text per row
    with (paths.raw_dir() / ARTIFACTS[1].key).open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r.get("file_id") and r.get("callsign"):
                out[r["file_id"].strip()] = r["callsign"].strip().upper()
    return out


def download(client: PoliteClient, manifest: dict[str, Any]) -> None:
    for a in ARTIFACTS:
        fetch(a, client, manifest)
    client.per_host_interval.setdefault(PDF_HOST, 0.25)  # S3 static hosting
    pdf_dir = paths.raw_dir() / "deepform" / "pdfs"
    failed = 0
    for r in labeled_rows():
        dest = pdf_dir / f"{r['file_id'].strip()}.pdf"
        if dest.exists() or not r.get("url"):
            continue
        try:
            client.get(r["url"].strip(), dest=dest)
        except FetchError as e:
            failed += 1
            print(f"deepform: {e}")
    if failed:
        print(f"deepform: {failed} PDFs failed to download")


def ground_truth(r: dict[str, str]) -> dict[str, Any]:
    gt: dict[str, Any] = {"currency": "USD"}
    if adv := r.get("advertiser", "").strip():
        gt["advertiser_name"] = adv  # the customer is the agency, which is not labelled
    if amt := decimal_amount(r.get("gross_amount")):
        gt["total_amount"] = {"amount": amt, "currency": "USD"}
    extra: dict[str, Any] = {}
    if cn := r.get("contract_num", "").strip():
        extra["contract_num"] = cn
    for k in ("flight_from", "flight_to"):
        if d := iso_date(r.get(k), dayfirst=False):
            extra[k] = d
    if extra:
        gt["extra"] = extra
    return gt


def convert() -> Iterator[EvalCase]:
    stations = callsigns()
    pdf_dir = paths.raw_dir() / "deepform" / "pdfs"
    for r in labeled_rows():
        fid = r["file_id"].strip()
        pdf = pdf_dir / f"{fid}.pdf"
        if not pdf.exists():
            continue
        station = stations.get(fid, "")
        yield EvalCase(
            doc_id=f"{SOURCE}:{fid}",
            source=SOURCE,
            doc_type="invoice",
            file_path=paths.rel(pdf),
            sha256=sha256_file(pdf),
            ground_truth=ground_truth(r),
            gt_quality="gold",
            split="dev",
            meta={
                "page_kind": "unknown",
                "group": station or fid,
                "station": station,
                "published": "2020",
                "license": LICENSE,
            },
        )
