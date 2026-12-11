"""Stratified holdout sample (spec §5.3): ~60 invoices, ~60 contracts, ~30 extra-messy scans.

Category per candidate: `messy_scan` if it is from UCSF (old litigation scans) and either not
yet ingested or its IR says most pages are scanned; otherwise the source's doc-type hint.
Selection round-robins over groups (station / collection) in a seeded random order, newest
documents first inside each group, so no vendor template or station dominates. Exact and
near-duplicates are removed first, and so is anything the API did not parse.

Re-sampling is stable: documents already in manifest.json keep their place and category as long
as they are still usable (they may already be labeled); only the gaps are filled with new picks.
"""

from __future__ import annotations

import json
import random
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ppdata import paths
from ppdata.dedupe import exact_dupes, near_dupes
from ppdata.scrapers.common import Candidate

TARGETS = {"invoice": 60, "contract": 60, "messy_scan": 30}
RESERVE = 0.3  # extra picks per category, used when labeling finds an unusable document


@dataclass
class IRInfo:
    text: str
    pages: int
    page_kinds: list[str]
    status: str


def ir_path(cand_id: str) -> Path:
    return paths.holdout_dir() / "ir" / f"{cand_id.replace(':', '_')}.json"


def load_ir(cand_id: str) -> IRInfo | None:
    p = ir_path(cand_id)
    if not p.exists():
        return None
    rec = json.loads(p.read_text(encoding="utf-8"))
    ir = rec.get("ir") or {}
    pages = ir.get("pages", [])
    text = "\n".join(b.get("text", "") for b in ir.get("blocks", []))
    return IRInfo(
        text=text,
        pages=len(pages),
        page_kinds=[str(pg.get("page_kind", "unknown")) for pg in pages],
        status=str(rec.get("status", "")),
    )


def category(c: Candidate, ir: IRInfo | None) -> str:
    scanned = (
        ir is not None
        and ir.page_kinds
        and sum(k == "scanned" for k in ir.page_kinds) / len(ir.page_kinds) >= 0.5
    )
    if c.source == "ucsf" and (ir is None or scanned):
        return "messy_scan"
    return c.doc_type_hint if c.doc_type_hint in ("invoice", "contract") else "contract"


def _year(c: Candidate) -> str:
    return (c.published or "")[:4] or "unknown"


def _usable(i: IRInfo | None) -> bool:
    # Not ingested yet is fine (pre-ingest sample); ingested means it must have parsed.
    return i is None or i.status == "parsed"


def select(
    cands: list[Candidate],
    seed: int,
    targets: dict[str, int] | None = None,
    previous: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Pick the sample. `previous` (the docs of an earlier manifest.json) are kept first."""
    targets = targets or TARGETS
    rng = random.Random(seed)
    infos = {c.cand_id: load_ir(c.cand_id) for c in cands}
    usable = [c for c in cands if _usable(infos[c.cand_id])]
    rng.shuffle(usable)
    prev = {d["cand_id"]: (i, d) for i, d in enumerate(previous or [])}
    # Earlier picks win dedupe ties, so a labeled document is never dropped as the duplicate.
    usable.sort(key=lambda c: prev[c.cand_id][0] if c.cand_id in prev else len(prev))
    exact = exact_dupes((c.cand_id, c.sha256) for c in usable)
    near = near_dupes(
        [
            (c.cand_id, i.text)
            for c in usable
            if c.cand_id not in exact and (i := infos[c.cand_id]) is not None
        ]
    )
    pool = [c for c in usable if c.cand_id not in exact and c.cand_id not in near]

    def entry(c: Candidate, cat: str, reserve: bool) -> dict[str, Any]:
        return {
            "cand_id": c.cand_id,
            "category": cat,
            "reserve": reserve,
            "source": c.source,
            "group": c.group,
            "published": c.published,
            "file_path": c.file_path,
            "sha256": c.sha256,
            "url": c.url,
        }

    kept: dict[str, list[Candidate]] = defaultdict(list)
    by_cat: dict[str, dict[str, list[Candidate]]] = defaultdict(lambda: defaultdict(list))
    for c in pool:
        if c.cand_id in prev:  # keeps its earlier category even if the IR now says otherwise
            kept[prev[c.cand_id][1]["category"]].append(c)
        else:
            by_cat[category(c, infos[c.cand_id])][c.group].append(c)
    picked: list[dict[str, Any]] = []
    for cat, want in targets.items():
        quota = want + round(want * RESERVE)
        n = 0
        for c in kept.get(cat, [])[:quota]:
            picked.append(entry(c, cat, n >= want))
            n += 1
        groups = by_cat.get(cat, {})
        order = list(groups)
        rng.shuffle(order)
        for g in order:  # newest first inside a group
            groups[g].sort(key=_year, reverse=True)
        while n < quota and any(groups[g] for g in order):
            for g in order:
                if groups[g] and n < quota:
                    picked.append(entry(groups[g].pop(0), cat, n >= want))
                    n += 1
    main = [p for p in picked if not p["reserve"]]
    info = infos
    composition = {
        "candidates": len(cands),
        "not_parsed": len(cands) - len(usable),
        "kept_from_previous": sum(1 for p in picked if p["cand_id"] in prev),
        "exact_duplicates": len(exact),
        "near_duplicates": len(near),
        "selected": dict(Counter(p["category"] for p in main)),
        "reserve": dict(Counter(p["category"] for p in picked if p["reserve"])),
        "by_source": dict(Counter(p["source"] for p in main)),
        "distinct_groups": len({p["group"] for p in main}),
        "by_year": dict(sorted(Counter((p["published"] or "")[:4] or "unknown" for p in main).items())),
        "native_vs_scanned": dict(
            Counter(
                (
                    "scanned"
                    if (i := info[p["cand_id"]]) and "scanned" in i.page_kinds
                    else "native"
                    if i
                    else "unknown"
                )
                for p in main
            )
        ),
        "pages": dict(
            Counter(
                (lambda n: "1" if n == 1 else "2-3" if n <= 3 else "4-8" if n <= 8 else "9+")(i.pages)
                if (i := info[p["cand_id"]])
                else "unknown"
                for p in main
            )
        ),
        "shortfall": {
            cat: max(0, want - sum(1 for p in main if p["category"] == cat)) for cat, want in targets.items()
        },
    }
    return picked, composition


def write_manifest(picked: list[dict[str, Any]], composition: dict[str, Any], seed: int) -> Path:
    p = paths.holdout_dir() / "manifest.json"
    p.write_text(
        json.dumps(
            {"version": 1, "seed": seed, "targets": TARGETS, "composition": composition, "docs": picked},
            indent=1,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return p
