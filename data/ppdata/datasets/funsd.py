"""FUNSD — 199 noisy scanned forms with key/value links. https://guillaumejaume.github.io/FUNSD/"""

from __future__ import annotations

import json
import zipfile
from collections.abc import Iterator
from typing import Any

from ppdata import paths
from ppdata.cases import EvalCase
from ppdata.datasets.common import Artifact, fetch
from ppdata.hashing import sha256_file
from ppdata.http import PoliteClient

SOURCE = "funsd"
LICENSE = "research use; no explicit license (derived from RVL-CDIP / IIT-CDIP); cite Jaume et al. 2019"
ARTIFACTS = [
    Artifact(
        "funsd/dataset.zip", "https://guillaumejaume.github.io/FUNSD/dataset.zip", approx_bytes=17_000_000
    )
]


def download(client: PoliteClient, manifest: dict[str, Any]) -> None:
    z = fetch(ARTIFACTS[0], client, manifest)
    out = paths.raw_dir() / "funsd"
    if not (out / "dataset").exists():
        with zipfile.ZipFile(z) as zf:
            zf.extractall(out)


def kv_pairs(ann: dict[str, Any]) -> list[dict[str, str]]:
    by_id = {e["id"]: e for e in ann["form"]}
    pairs = []
    for e in ann["form"]:
        if e["label"] != "question":
            continue
        for a, b in e.get("linking", []):
            other = by_id.get(b if a == e["id"] else a)
            if other is not None and other["label"] == "answer" and other["text"].strip():
                pairs.append({"key": e["text"].strip(), "value": other["text"].strip()})
    return pairs


def convert() -> Iterator[EvalCase]:
    root = paths.raw_dir() / "funsd" / "dataset"
    for folder, official in (("training_data", "train"), ("testing_data", "test")):
        for ann_path in sorted((root / folder / "annotations").glob("*.json")):
            img = root / folder / "images" / f"{ann_path.stem}.png"
            ann = json.loads(ann_path.read_text(encoding="utf-8"))
            yield EvalCase(
                doc_id=f"{SOURCE}:{ann_path.stem}",
                source=SOURCE,
                doc_type="form",
                file_path=paths.rel(img),
                sha256=sha256_file(img),
                ground_truth={"kv_pairs": kv_pairs(ann)},
                gt_quality="gold",
                split="dev",
                meta={"page_kind": "scanned", "pages": 1, "official_split": official, "license": LICENSE},
            )
