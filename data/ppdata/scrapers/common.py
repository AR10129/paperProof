"""Candidate manifest shared by the holdout scrapers (spec §5.3)."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ppdata import paths


@dataclass
class Candidate:
    cand_id: str  # "<source>:<source id>"
    source: str  # fcc | ucsf
    url: str
    retrieved_at: str
    sha256: str
    bytes: int
    file_path: str  # relative to data/
    doc_type_hint: str  # invoice | contract | other (from source metadata / filename)
    group: str  # separation unit: station callsign / UCSF collection
    published: str | None  # ISO date (or year) the record was published/created
    terms: str
    meta: dict[str, Any] = field(default_factory=dict)


def holdout_files_dir() -> Path:
    return paths.holdout_dir() / "files"


def candidates_path() -> Path:
    return paths.holdout_dir() / "manifest.candidates.json"


def load_candidates() -> dict[str, Candidate]:
    p = candidates_path()
    if not p.exists():
        return {}
    raw = json.loads(p.read_text(encoding="utf-8"))
    return {c["cand_id"]: Candidate(**c) for c in raw["candidates"]}


def save_candidates(cands: Iterable[Candidate]) -> None:
    p = candidates_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    items = sorted((asdict(c) for c in cands), key=lambda c: c["cand_id"])
    p.write_text(
        json.dumps({"version": 1, "candidates": items}, indent=1, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
