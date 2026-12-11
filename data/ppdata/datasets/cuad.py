"""CUAD v1 — 510 commercial contracts, 41 lawyer-annotated clause categories. CC BY 4.0."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import zipfile
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ppdata import paths
from ppdata.cases import EvalCase
from ppdata.datasets.common import Artifact, fetch
from ppdata.hashing import sha256_file
from ppdata.http import PoliteClient

SOURCE = "cuad"
LICENSE = "CC BY 4.0 (The Atticus Project, Zenodo 4595826)"
ARTIFACTS = [
    Artifact(
        "cuad/CUAD_v1.zip",
        "https://zenodo.org/records/4595826/files/CUAD_v1.zip?download=1",
        md5="c38f490a984420b8a62600db401fafd5",
        approx_bytes=106_000_000,
    )
]


def download(client: PoliteClient, manifest: dict[str, Any]) -> None:
    z = fetch(ARTIFACTS[0], client, manifest)
    out = paths.raw_dir() / "cuad"
    if not (out / "CUAD_v1" / "CUAD_v1.json").exists():
        with zipfile.ZipFile(z) as zf:
            for info in zf.infolist():
                name = info.filename
                if info.is_dir() or "__MACOSX" in name or not name.endswith((".pdf", ".PDF", "CUAD_v1.json")):
                    continue
                target = out / _safe_relpath(name)
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)


def _safe_relpath(name: str) -> Path:
    """Zip member -> safe relative path: no traversal, whitespace collapsed, short enough for Windows."""
    parts = [re.sub(r"\s+", " ", seg).strip().rstrip(".") for seg in name.split("/")]
    parts = [seg for seg in parts if seg and seg not in {".", ".."}]
    stem, dot, ext = parts[-1].rpartition(".")
    if len(parts[-1]) > 120:
        parts[-1] = f"{stem[:110].rstrip()}.{ext}" if dot else parts[-1][:120]
    return Path(*parts)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def ground_truth(paragraphs: list[dict[str, Any]]) -> dict[str, Any]:
    clauses: dict[str, list[str]] = defaultdict(list)
    for para in paragraphs:
        for qa in para["qas"]:
            category = qa["id"].rsplit("__", 1)[-1]
            for ans in qa.get("answers", []):
                t = ans["text"].strip()
                if t and t not in clauses[category]:
                    clauses[category].append(t)
    gt: dict[str, Any] = {"clauses": dict(sorted(clauses.items()))}
    if clauses.get("Parties"):
        gt["parties"] = clauses["Parties"]
    if clauses.get("Governing Law"):
        gt["governing_law"] = clauses["Governing Law"][0]
    if clauses.get("Document Name"):
        gt["title"] = clauses["Document Name"][0]
    return gt


def convert() -> Iterator[EvalCase]:
    root = paths.raw_dir() / "cuad" / "CUAD_v1"
    pdfs: dict[str, Path] = {_norm(p.stem): p for p in root.rglob("*") if p.suffix.lower() == ".pdf"}
    data = json.loads((root / "CUAD_v1.json").read_text(encoding="utf-8"))["data"]
    missing = 0
    for entry in data:
        key = _norm(entry["title"])
        pdf = pdfs.get(key)
        if pdf is None:  # names truncated on extraction (_safe_relpath) match by prefix
            cands = [p for k, p in pdfs.items() if len(k) >= 60 and key.startswith(k)]
            pdf = cands[0] if len(cands) == 1 else None
        if pdf is None:
            missing += 1
            continue
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", entry["title"])
        doc_key = (
            safe
            if len(safe) <= 100
            else f"{safe[:90]}_{hashlib.sha256(entry['title'].encode()).hexdigest()[:8]}"
        )
        yield EvalCase(
            doc_id=f"{SOURCE}:{doc_key}",
            source=SOURCE,
            doc_type="contract",
            file_path=paths.rel(pdf),
            sha256=sha256_file(pdf),
            ground_truth=ground_truth(entry["paragraphs"]),
            gt_quality="gold",
            split="dev",
            meta={"page_kind": "unknown", "group": doc_key, "license": LICENSE},
        )
    if missing:
        print(f"cuad: {missing} JSON entries without a matching PDF were skipped")
