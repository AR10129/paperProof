"""Fixed, versioned splits (EVAL_PLAN.md §2, ADR-0020).

`data/manifests/splits.v1.json` maps doc_id -> {split, sha256, group}. Once a doc is in the
manifest its split never changes; new docs are appended. Assignment rules, in order:

1. real-holdout sources -> real_holdout
2. synthetic layouts held out -> test_unseen_layout
3. the dataset's official split: official test -> test, anything else -> dev
4. stable hash of the group key: TEST_FRACTION -> test, rest -> dev (a group never straddles)
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ppdata import paths
from ppdata.cases import EvalCase, Split
from ppdata.hashing import unit_interval

VERSION = 1
TEST_FRACTION = 0.2
HASH_SALT = "splits.v1"
HOLDOUT_SOURCES = frozenset({"fcc_holdout", "ucsf_holdout"})
# Synthetic layouts that appear only in test_unseen_layout (3 of 12 invoice, 1 of 5 PO/claim).
UNSEEN_LAYOUTS = frozenset({"inv_k_ledger", "inv_l_minimal_mono", "inv_j_two_column", "po_e_claim_dental"})


class SplitError(Exception):
    pass


def manifest_path() -> Path:
    return paths.manifests_dir() / f"splits.v{VERSION}.json"


def group_of(case: EvalCase) -> str:
    # Only an explicit group: seen synthetic layouts must land in both dev and test.
    g = case.meta.get("group")
    return f"{case.source}:{g}" if g else case.doc_id


def assign(case: EvalCase) -> Split:
    if case.source in HOLDOUT_SOURCES:
        return "real_holdout"
    if case.meta.get("layout_id") in UNSEEN_LAYOUTS:
        return "test_unseen_layout"
    official = case.meta.get("official_split")
    if official:
        return "test" if str(official).lower() in {"test", "test-a", "testing"} else "dev"
    return "test" if unit_interval(group_of(case), HASH_SALT) < TEST_FRACTION else "dev"


def load_manifest(path: Path | None = None) -> dict[str, Any]:
    p = path or manifest_path()
    if not p.exists():
        return {"version": VERSION, "docs": {}}
    data: dict[str, Any] = json.loads(p.read_text(encoding="utf-8"))
    return data


def with_known_splits(cases: Iterable[EvalCase]) -> Iterator[EvalCase]:
    known = load_manifest()["docs"]
    for c in cases:
        split = known[c.doc_id]["split"] if c.doc_id in known else assign(c)
        yield c.model_copy(update={"split": split})


def build(cases: Iterable[EvalCase], existing: dict[str, Any]) -> tuple[dict[str, Any], list[EvalCase]]:
    """Return (new manifest, cases with split set). Existing assignments are kept verbatim."""
    docs: dict[str, Any] = dict(existing.get("docs", {}))
    out: list[EvalCase] = []
    for c in cases:
        prev = docs.get(c.doc_id)
        if prev is not None:
            if prev["sha256"] != c.sha256:
                raise SplitError(
                    f"{c.doc_id}: file changed since it was split (sha256 differs); "
                    "give the new file a new doc_id"
                )
            split = prev["split"]
        else:
            split = assign(c)
            docs[c.doc_id] = {"split": split, "sha256": c.sha256, "group": group_of(c)}
        out.append(c.model_copy(update={"split": split}))
    manifest = {
        "version": VERSION,
        "rules": {
            "test_fraction": TEST_FRACTION,
            "hash_salt": HASH_SALT,
            "holdout_sources": sorted(HOLDOUT_SOURCES),
            "unseen_layouts": sorted(UNSEEN_LAYOUTS),
        },
        "updated": existing.get("updated")
        if len(docs) == len(existing.get("docs", {}))
        else datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "docs": dict(sorted(docs.items())),
    }
    return manifest, out


def check(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """Problems that make `new` an invalid successor of `old` (moved/removed docs, straddling groups)."""
    problems: list[str] = []
    new_docs = new.get("docs", {})
    for doc_id, prev in old.get("docs", {}).items():
        cur = new_docs.get(doc_id)
        if cur is None:
            problems.append(f"{doc_id}: removed from manifest")
        elif cur["split"] != prev["split"]:
            problems.append(f"{doc_id}: moved {prev['split']} -> {cur['split']}")
        elif cur["sha256"] != prev["sha256"]:
            problems.append(f"{doc_id}: sha256 changed")
    splits_by_group: dict[str, set[str]] = defaultdict(set)
    for doc_id, d in new_docs.items():
        if d["group"] != doc_id:  # docs that are their own group can't straddle
            splits_by_group[d["group"]].add(d["split"])
    for g, s in sorted(splits_by_group.items()):
        if {"dev", "test"} <= s or ("real_holdout" in s and len(s) > 1):
            problems.append(f"group {g} straddles splits {sorted(s)}")
    return problems


def write_manifest(manifest: dict[str, Any], path: Path | None = None) -> None:
    p = path or manifest_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(manifest, indent=1, sort_keys=False) + "\n", encoding="utf-8", newline="\n")


def summary(manifest: dict[str, Any]) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for doc_id, d in manifest["docs"].items():
        out[doc_id.split(":", 1)[0]][d["split"]] += 1
    return {k: dict(v) for k, v in sorted(out.items())}
