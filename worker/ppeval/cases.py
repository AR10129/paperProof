"""Eval cases and the fixed subsets they are drawn into.

A subset is a committed list of doc_ids, so two runs of `dev/small` always score the same
documents. Subsets nest (small is inside medium) and are stratified by source.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ppeval import paths

# Eval doc_type -> the extraction schema used for it. Types that are absent are out of scope
# (classified `other`, never extracted): forms and claim forms.
EXTRACTION_TYPE = {
    "invoice": "invoice",
    "purchase_order": "invoice",
    "receipt": "receipt",
    "contract": "contract",
}
# Long documents are left out of the subsets: parsing is CPU-only on the development machine.
# Every report states this cap, because it makes contracts look easier than they are.
MAX_PAGES = 10
# Real contracts are long: the contract subsets allow more, and nothing else (EDGE_CASES #17).
SUBSET_MAX_PAGES = {"contracts": 60, "calibration": 20}
QUOTAS: dict[str, dict[str, dict[str, int]]] = {
    "dev": {
        # Committed as fixtures for the CI gate, so only sources we may redistribute:
        # our own synthetic documents and CUAD (CC BY 4.0).
        "ci": {"synthetic": 40, "cuad": 10},
        "small": {"cord": 8, "sroie": 8, "deepform": 8, "synthetic": 14, "cuad": 6, "kleister_nda": 6},
        "medium": {"cord": 35, "sroie": 35, "deepform": 35, "synthetic": 45, "cuad": 25, "kleister_nda": 25},
        "contracts": {"cuad": 24, "kleister_nda": 8},
        # Confidence is fitted here, on the documents that are in none of the subsets above: the
        # rules were written while looking at those, so they are right there more often (ADR-0009).
        "calibration": {
            "cord": 90,
            "sroie": 90,
            "deepform": 45,
            "synthetic": 100,
            "cuad": 45,
            "kleister_nda": 42,
        },
    },
    "test": {
        "small": {"cord": 8, "sroie": 8, "deepform": 8, "synthetic": 14, "cuad": 6, "kleister_nda": 6},
        "contracts": {"cuad": 40, "kleister_nda": 15},
    },
    "test_unseen_layout": {"small": {"synthetic": 20}},
}


class HoldoutError(RuntimeError):
    """The real holdout was requested without explicit permission."""


@dataclass(frozen=True)
class Case:
    doc_id: str
    source: str
    doc_type: str
    file_path: str
    sha256: str
    ground_truth: dict[str, Any]
    split: str
    gt_quality: str = "gold"
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def extraction_type(self) -> str | None:
        return EXTRACTION_TYPE.get(self.doc_type)


def read_jsonl(path: Path) -> Iterator[Case]:
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield Case(**json.loads(line))


def all_cases() -> Iterator[Case]:
    for p in sorted((paths.data_dir() / "cases").glob("*.jsonl")):
        yield from read_jsonl(p)


def _rank(doc_id: str) -> str:
    return hashlib.sha256(f"subsets.v1:{doc_id}".encode()).hexdigest()


def page_count(case: Case) -> int:
    path = paths.data_dir() / case.file_path
    if path.suffix.lower() != ".pdf":
        return 1
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    with pymupdf.open(path) as d:
        return len(d)


def build_subsets(cases: Iterable[Case]) -> dict[str, Any]:
    """Pick each subset by hash order, so it depends only on doc_ids, quotas and the page cap."""
    pool: dict[tuple[str, str], list[Case]] = {}
    for c in cases:
        if c.extraction_type and c.split in QUOTAS:
            pool.setdefault((c.split, c.source), []).append(c)
    ranked = {k: sorted(v, key=lambda c: _rank(c.doc_id)) for k, v in pool.items()}
    pages: dict[str, int] = {}
    out: dict[str, Any] = {}
    for split, by_name in QUOTAS.items():
        for name, quota in by_name.items():
            picked: list[str] = []
            cap = SUBSET_MAX_PAGES.get(name, MAX_PAGES)
            for source, n in quota.items():
                got = 0
                for c in ranked.get((split, source), []):
                    if got == n:
                        break
                    if c.doc_id not in pages:
                        pages[c.doc_id] = page_count(c)
                    if pages[c.doc_id] <= cap:
                        picked.append(c.doc_id)
                        got += 1
                if got < n:
                    raise ValueError(f"{split}/{name}: only {got} of {n} {source} documents available")
            out[f"{split}/{name}"] = sorted(picked)
    return {"version": 1, "max_pages": MAX_PAGES, "subset_max_pages": SUBSET_MAX_PAGES, "subsets": out}


def load_subset(split: str, subset: str) -> list[Case]:
    if split == "real_holdout":
        raise HoldoutError("the real holdout is for final numbers only and is never loaded by subset")
    data = json.loads(paths.subsets_path().read_text(encoding="utf-8"))
    key = f"{split}/{subset}"
    if key not in data["subsets"]:
        raise KeyError(f"no subset {key} (have: {', '.join(data['subsets'])})")
    wanted = set(data["subsets"][key])
    found = {c.doc_id: c for c in all_cases() if c.doc_id in wanted}
    if missing := wanted - set(found):
        raise FileNotFoundError(
            f"{len(missing)} cases of {key} are not on disk; run `ppdata download/convert/synth`"
        )
    wrong = [d for d, c in found.items() if c.split != split]
    if wrong:
        raise ValueError(f"{key}: {wrong[0]} is in split {found[wrong[0]].split}")
    return [found[d] for d in sorted(found)]
