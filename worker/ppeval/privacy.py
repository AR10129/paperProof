"""How much personal data the redactor misses, and how much else it hides (evals/privacy)."""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from collections.abc import Callable
from typing import Any

from paperproof_worker.redact import REDACTOR_VERSION, hide, redact_ir
from ppeval import paths
from ppeval.cases import Case

DATA = "personal_data.v1.json"
TITLES = ("ing", "dipl", "dott", "prof", "mrs", "miss", "phd", "dds", "dvm")  # identify nobody


def load() -> dict[str, Any]:
    p = paths.repo_root() / "evals" / "privacy" / DATA
    data: dict[str, Any] = json.loads(p.read_text(encoding="utf-8"))
    return data


def squash(s: str) -> str:
    return re.sub(r"\s+", "", s).lower()


def left(value: str, kind: str, text: str) -> bool:
    """Is enough of the value still there to identify somebody? Of a name, any whole part of it."""
    if kind == "PERSON":
        parts = [w for w in re.findall(r"[^\W\d_]{3,}", value) if w.lower() not in TITLES]
        return any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text, re.I) for w in parts)
    return squash(value) in squash(text)


def measure_lines(rows: list[dict[str, Any]]) -> dict[str, Any]:
    seen: Counter[str] = Counter()
    missed: Counter[str] = Counter()
    examples = []
    clean_hidden = []
    for row in rows:
        h = hide([row["text"]])
        if h.restore(h.texts[0]) != row["text"]:
            raise AssertionError(f"not restored: {row['text']!r}")
        if not row["values"] and h.values:
            clean_hidden.append((row["text"], sorted(h.values.values())))
        for v in row["values"]:
            seen[v["kind"]] += 1
            if left(v["text"], v["kind"], h.texts[0]):
                missed[v["kind"]] += 1
                examples.append((v["kind"], row["text"], h.texts[0]))
    n_clean = sum(not r["values"] for r in rows)
    return {
        "hidden": {k: (seen[k] - missed[k], seen[k]) for k in sorted(seen)},
        "clean_lines_touched": (len(clean_hidden), n_clean),
        "missed": examples,
        "clean_hidden": clean_hidden,
    }


def measure_documents(
    cases: list[Case], load_ir: Callable[[Case], dict[str, Any]], labels: dict[str, list[dict[str, str]]]
) -> dict[str, Any]:
    """Only values that the parser read in full count: what is not in the text cannot leak from it."""
    seen: Counter[str] = Counter()
    missed: Counter[str] = Counter()
    examples, seconds, pages = [], 0.0, 0
    for c in cases:
        ir = load_ir(c)["ir"]
        if ir is None or c.doc_id not in labels:
            continue
        before = "\n".join(b["text"] for b in ir["blocks"])
        t0 = time.perf_counter()
        red, _ = redact_ir(ir)
        seconds += time.perf_counter() - t0
        pages += len(ir["pages"])
        after = "\n".join(b["text"] for b in red["blocks"])
        for v in labels[c.doc_id]:
            if squash(v["text"]) not in squash(before):
                continue
            seen[v["kind"]] += 1
            if left(v["text"], v["kind"], after):
                missed[v["kind"]] += 1
                examples.append((v["kind"], c.doc_id, v["text"]))
    return {
        "hidden": {k: (seen[k] - missed[k], seen[k]) for k in sorted(seen)},
        "missed": examples,
        "seconds_per_page": round(seconds / max(pages, 1), 2),
    }


def markdown(split: str, lines: dict[str, Any], docs: dict[str, Any] | None) -> str:
    out = [
        f"## Personal data, `{split}`",
        "",
        f"`{REDACTOR_VERSION}`. Hidden / present.",
        "",
        "| kind | lines | documents |",
        "|---|--:|--:|",
    ]
    d = docs["hidden"] if docs else {}

    def cell(x: tuple[int, int] | None) -> str:
        return f"{x[0]}/{x[1]} ({100 * x[0] / x[1]:.1f}%)" if x else "–"

    kinds = sorted({*lines["hidden"], *d})
    out += [f"| {k} | {cell(lines['hidden'].get(k))} | {cell(d.get(k))} |" for k in kinds]

    def total(h: dict[str, tuple[int, int]]) -> tuple[int, int] | None:
        return (sum(a for a, _ in h.values()), sum(b for _, b in h.values())) if h else None

    out.append(f"| **all** | {cell(total(lines['hidden']))} | {cell(total(d))} |")
    a, b = lines["clean_lines_touched"]
    out += ["", f"Lines without personal data in which something was hidden: {a} of {b}."]
    if docs:
        out.append(f"Time: {docs['seconds_per_page']} s per page.")
    return "\n".join(out) + "\n"
