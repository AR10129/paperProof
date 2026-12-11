"""Kleister-NDA — EDGAR NDAs: parties, effective date, jurisdiction, term. https://github.com/applicaai/kleister-nda"""

from __future__ import annotations

import lzma
import subprocess
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from ppdata import paths
from ppdata.cases import EvalCase
from ppdata.datasets.common import ChecksumError, git_sparse_checkout, save_manifest
from ppdata.datasets.convert_util import underscores
from ppdata.hashing import sha256_file
from ppdata.http import PoliteClient

SOURCE = "kleister_nda"
LICENSE = "public SEC EDGAR filings; dataset repo has no explicit license (applicaai/kleister-nda)"
REPO = "https://github.com/applicaai/kleister-nda.git"
KEY = "kleister_nda/git"
# dev-0 has published answers; test-A does not, so dev-0 serves as this dataset's test split.
SPLITS = {"train": "train", "dev-0": "test"}


def download(client: PoliteClient, manifest: dict[str, Any]) -> None:
    del client  # git does its own transfer
    dest = paths.raw_dir() / "kleister_nda"
    pinned = manifest["artifacts"].get(KEY, {}).get("sha256", "")
    git_sparse_checkout(REPO, dest, pinned, ["train", "dev-0", "documents"])
    head = subprocess.run(
        ["git", "-C", str(dest), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    if pinned and head != pinned:
        raise ChecksumError(f"kleister-nda at {head}, pinned {pinned}")
    if not pinned:
        manifest["artifacts"][KEY] = {
            "url": REPO,
            "sha256": head,
            "note": "git commit id",
            "first_fetched": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        save_manifest(manifest)


def parse_expected(line: str) -> dict[str, Any]:
    gt: dict[str, Any] = {}
    parties: list[str] = []
    for tok in line.split():
        if "=" not in tok:
            continue
        k, v = tok.split("=", 1)
        if k == "party":
            parties.append(underscores(v))
        elif k == "effective_date":
            gt["effective_date"] = v
        elif k == "jurisdiction":
            gt["governing_law"] = underscores(v)
        elif k == "term":
            gt["term"] = underscores(v)
    if parties:
        gt["parties"] = parties
    return gt


def convert() -> Iterator[EvalCase]:
    root = paths.raw_dir() / "kleister_nda"
    for folder, official in SPLITS.items():
        with lzma.open(root / folder / "in.tsv.xz", "rt", encoding="utf-8") as f:
            names = [ln.split("\t", 1)[0] for ln in f]
        expected = (root / folder / "expected.tsv").read_text(encoding="utf-8").splitlines()
        for name, exp in zip(names, expected, strict=True):
            pdf = root / "documents" / name
            if not pdf.exists():
                continue
            yield EvalCase(
                doc_id=f"{SOURCE}:{pdf.stem}",
                source=SOURCE,
                doc_type="contract",
                file_path=paths.rel(pdf),
                sha256=sha256_file(pdf),
                ground_truth=parse_expected(exp),
                gt_quality="gold",
                split="dev",
                meta={"page_kind": "native", "official_split": official, "license": LICENSE},
            )
