"""CORD v2 — Indonesian receipts with menu items and totals. CC BY 4.0."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

from ppdata import paths
from ppdata.cases import EvalCase
from ppdata.datasets.common import Artifact, fetch
from ppdata.datasets.convert_util import digits_amount
from ppdata.datasets.hf_parquet import hf_url, image_ext, rows
from ppdata.hashing import sha256_bytes
from ppdata.http import PoliteClient

SOURCE = "cord"
LICENSE = "CC BY 4.0 (naver-clova-ix/cord-v2)"
REPO = "naver-clova-ix/cord-v2"
FILES = {
    "train": [
        "data/train-00000-of-00004-b4aaeceff1d90ecb.parquet",
        "data/train-00001-of-00004-7dbbe248962764c5.parquet",
        "data/train-00002-of-00004-688fe1305a55e5cc.parquet",
        "data/train-00003-of-00004-2d0cd200555ed7fd.parquet",
    ],
    "validation": ["data/validation-00000-of-00001-cc3c5779fe22e8ca.parquet"],
    "test": ["data/test-00000-of-00001-9c204eb3f4e11791.parquet"],
}
ARTIFACTS = [
    Artifact(f"cord/{f.rsplit('/', 1)[1]}", hf_url(REPO, f), approx_bytes=500_000_000)
    for fs in FILES.values()
    for f in fs
]


def download(client: PoliteClient, manifest: dict[str, Any]) -> None:
    for a in ARTIFACTS:
        fetch(a, client, manifest)


def _first(v: Any) -> dict[str, Any]:
    return v[0] if isinstance(v, list) and v else (v if isinstance(v, dict) else {})


def ground_truth(gt_parse: dict[str, Any]) -> dict[str, Any]:
    gt: dict[str, Any] = {}
    menu = gt_parse.get("menu") or []
    menu = [menu] if isinstance(menu, dict) else menu
    items = []
    for it in menu:
        name = it.get("nm")
        if isinstance(name, list):
            name = " ".join(str(x) for x in name)
        price = it.get("price")
        li: dict[str, Any] = {"description": str(name or "").strip()}
        amt = digits_amount(price if isinstance(price, str) else None)
        if amt:
            li["amount"] = {"amount": amt, "currency": "IDR"}
        cnt = it.get("cnt")
        q = digits_amount(cnt) if isinstance(cnt, str) else None
        if q:
            li["quantity"] = q
        if li["description"]:
            items.append(li)
    if items:
        gt["line_items"] = items
    sub = _first(gt_parse.get("sub_total"))
    tot = _first(gt_parse.get("total"))
    for key, raw in (
        ("subtotal", sub.get("subtotal_price")),
        ("tax_total", sub.get("tax_price")),
        ("total_amount", tot.get("total_price")),
    ):
        amt = digits_amount(raw) if isinstance(raw, str) else None
        if amt:
            gt[key] = {"amount": amt, "currency": "IDR"}
    return gt


def convert() -> Iterator[EvalCase]:
    out = paths.raw_dir() / "cord" / "images"
    out.mkdir(parents=True, exist_ok=True)
    for official, files in FILES.items():
        idx = 0
        for f in files:
            for row in rows(paths.raw_dir() / "cord" / f.rsplit("/", 1)[1]):
                data = row["image"]["bytes"]
                img = out / f"{official}_{idx:04d}.{image_ext(data)}"
                if not img.exists():
                    img.write_bytes(data)
                gt = ground_truth(json.loads(row["ground_truth"]).get("gt_parse", {}))
                yield EvalCase(
                    doc_id=f"{SOURCE}:{official}_{idx:04d}",
                    source=SOURCE,
                    doc_type="receipt",
                    file_path=paths.rel(img),
                    sha256=sha256_bytes(data),
                    ground_truth=gt,
                    gt_quality="gold",
                    split="dev",
                    meta={"page_kind": "scanned", "pages": 1, "official_split": official, "license": LICENSE},
                )
                idx += 1
