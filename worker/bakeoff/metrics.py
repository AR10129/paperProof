"""Bake-off metrics.

text  : CER / WER (order-sensitive, Levenshtein) and bag-of-words F1 (order-free,
        separates OCR errors from reading-order errors).
tables: ICDAR-2013-style adjacency-relation F1 (each non-empty cell with its
        nearest non-empty right and down neighbour), robust to index offsets;
        plus logical table count.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from rapidfuzz.distance import Levenshtein

from bakeoff.synth import DocSpec, Table

_PUNCT = re.compile(r"[^\w.,:/-]+")


def norm_word(w: str) -> str:
    return _PUNCT.sub("", w).lower()


def tokens(words: list[str]) -> list[str]:
    return [t for t in (norm_word(w) for w in words) if t]


def ir_words(ir: dict[str, Any]) -> list[str]:
    """IR text in reading order. A table block contributes the cells of its table
    that sit on the block's page (row-major), so a merged table's pieces stay in
    page order, like the ground truth."""
    tables = {t["table_id"]: t for t in ir["tables"]}
    words: list[str] = []
    for b in sorted(ir["blocks"], key=lambda b: b["reading_order"]):
        tid = b.get("table_id")
        if b["type"] == "table" and tid in tables:
            cells = [c for c in tables[tid]["cells"] if c["page_no"] == b["page_no"]]
            for c in sorted(cells, key=lambda c: (c["row"], c["col"])):
                words += c["text"].split()
        else:
            words += b["text"].split()
    return words


def gt_words(spec: DocSpec, pages: list[int] | None) -> list[str]:
    idx = [p - 1 for p in pages] if pages else range(len(spec.pages))
    words: list[str] = []
    seen_header: list[str] | None = None
    for i in idx:
        p = spec.pages[i]
        if p.header:
            words += p.header.split()
        for b in p.blocks:
            if b.table:
                rows = b.table.rows
                # A repeated header row is dropped by a correct merge; GT follows the logical table.
                if seen_header == rows[0] and i > 0 and spec.pages[i - 1].blocks[-1].table is not None:
                    rows = rows[1:]
                for row in rows:
                    for cell in row:
                        words += cell.split()
                seen_header = b.table.rows[0]
            else:
                words += b.text.split()
        if p.footer:
            words += p.footer.split()
    return words


def text_scores(gt: list[str], pred: list[str]) -> dict[str, float]:
    g, p = tokens(gt), tokens(pred)
    gs, ps = " ".join(g), " ".join(p)
    cer = Levenshtein.distance(gs, ps) / max(1, len(gs))
    wer = Levenshtein.distance(g, p) / max(1, len(g))
    gc, pc = Counter(g), Counter(p)
    tp = sum((gc & pc).values())
    prec, rec = tp / max(1, sum(pc.values())), tp / max(1, sum(gc.values()))
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"cer": round(cer, 4), "wer": round(wer, 4), "bow_f1": round(f1, 4)}


def _norm_cell(t: str) -> str:
    return " ".join(tokens(t.split()))


def _relations(grid: dict[tuple[int, int], str]) -> Counter[tuple[str, str, str]]:
    rel: Counter[tuple[str, str, str]] = Counter()
    for (r, c), text in grid.items():
        right = [(cc, t) for (rr, cc), t in grid.items() if rr == r and cc > c]
        down = [(rr, t) for (rr, cc), t in grid.items() if cc == c and rr > r]
        if right:
            rel[(text, min(right)[1], "h")] += 1
        if down:
            rel[(text, min(down)[1], "v")] += 1
    return rel


def gt_relations(tables: list[Table]) -> Counter[tuple[str, str, str]]:
    total: Counter[tuple[str, str, str]] = Counter()
    for t in tables:
        grid = {
            (r, c): _norm_cell(x) for r, row in enumerate(t.rows) for c, x in enumerate(row) if _norm_cell(x)
        }
        total += _relations(grid)
    return total


def ir_relations(ir: dict[str, Any]) -> Counter[tuple[str, str, str]]:
    total: Counter[tuple[str, str, str]] = Counter()
    for t in ir["tables"]:
        grid = {(c["row"], c["col"]): _norm_cell(c["text"]) for c in t["cells"] if _norm_cell(c["text"])}
        total += _relations(grid)
    return total


def table_scores(spec: DocSpec, ir: dict[str, Any], pages: list[int] | None) -> dict[str, float] | None:
    if pages:  # photo: only what was photographed
        spec = DocSpec(spec.doc_id, spec.family, [spec.pages[p - 1] for p in pages], spec.lang)
    logical = spec.logical_tables()
    if not logical:
        return None
    g, p = gt_relations(logical), ir_relations(ir)
    tp = sum((g & p).values())
    prec, rec = tp / max(1, sum(p.values())), tp / max(1, sum(g.values()))
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {
        "adj_precision": round(prec, 4),
        "adj_recall": round(rec, 4),
        "adj_f1": round(f1, 4),
        "gt_tables": len(logical),
        "pred_tables": len(ir["tables"]),
    }
