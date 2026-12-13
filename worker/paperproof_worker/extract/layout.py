"""Rebuild visual lines from IR spans: rows of words, cut into segments at wide gaps.

Parsers group text into blocks in different ways; printed forms are read by position. A
segment is a run of words with normal spacing, so `Invoice No:      F685933` is two segments
on one line.
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median
from typing import Any


@dataclass(frozen=True)
class Segment:
    text: str
    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    block_id: str
    # The text each block contributes, in order: a label and its value can be in two blocks.
    parts: tuple[tuple[str, str], ...] = ()

    @property
    def height(self) -> float:
        return self.y1 - self.y0


@dataclass(frozen=True)
class Line:
    page: int
    segments: tuple[Segment, ...]

    @property
    def text(self) -> str:
        return "  ".join(s.text for s in self.segments)

    @property
    def y0(self) -> float:
        return min(s.y0 for s in self.segments)

    @property
    def y1(self) -> float:
        return max(s.y1 for s in self.segments)


def _block_words(b: dict[str, Any]) -> list[tuple[str, float, float, float, float, str, int]]:
    spans = [(s["text"], *s["bbox"]) for s in b["spans"] if s["text"].strip()]
    if not spans and b["text"].strip():
        x0, y0, x1, y1 = b["bbox"]
        rows = [r for r in b["text"].split("\n") if r.strip()]
        h = (y1 - y0) / len(rows)
        spans = [(r, x0, y0 + i * h, x1, y0 + (i + 1) * h) for i, r in enumerate(rows)]
    return [(t.strip(), x0, y0, x1, y1, b["block_id"], b["page_no"]) for t, x0, y0, x1, y1 in spans]


def build_lines(ir: dict[str, Any]) -> list[Line]:
    words: dict[int, list[tuple[str, float, float, float, float, str, int]]] = {}
    seen: dict[tuple[int, str], list[tuple[float, float]]] = {}
    for b in ir["blocks"]:
        for w in _block_words(b):
            at = seen.setdefault((w[6], w[0]), [])
            # Overlapping blocks can both claim a word, with boxes a point or two apart.
            if all(abs(w[1] - x) > 3 or abs(w[2] - y) > 3 for x, y in at):
                at.append((w[1], w[2]))
                words.setdefault(w[6], []).append(w)
    out: list[Line] = []
    for page in sorted(words):
        rows: list[list[tuple[str, float, float, float, float, str, int]]] = []
        for w in sorted(words[page], key=lambda w: ((w[2] + w[4]) / 2, w[1])):
            mid = (w[2] + w[4]) / 2
            if rows:
                last = rows[-1]
                centre = median((x[2] + x[4]) / 2 for x in last)
                height = median(x[4] - x[2] for x in last)
                if abs(mid - centre) <= 0.5 * max(1.0, min(height, w[4] - w[2])):
                    last.append(w)
                    continue
            rows.append([w])
        for row in rows:
            out.append(Line(page, tuple(_segments(sorted(row, key=lambda w: w[1])))))
    return out


def _segments(row: list[tuple[str, float, float, float, float, str, int]]) -> list[Segment]:
    segs: list[Segment] = []
    for t, x0, y0, x1, y1, bid, page in row:
        if segs:
            p = segs[-1]
            if x0 - p.x1 <= 0.9 * max(1.0, min(p.height, y1 - y0)):
                parts = list(p.parts)
                if parts[-1][0] == bid:
                    parts[-1] = (bid, f"{parts[-1][1]} {t}")
                else:
                    parts.append((bid, t))
                segs[-1] = Segment(
                    f"{p.text} {t}",
                    page,
                    p.x0,
                    min(p.y0, y0),
                    max(p.x1, x1),
                    max(p.y1, y1),
                    p.block_id,
                    tuple(parts),
                )
                continue
        segs.append(Segment(t, page, x0, y0, x1, y1, bid, ((bid, t),)))
    return segs


def below(lines: list[Line], i: int, seg: Segment, max_lines: int = 1, max_gap: float = 2.0) -> list[Segment]:
    """Segments under `seg` that overlap it horizontally or share its left edge, nearest first."""
    out: list[Segment] = []
    bottom, h = seg.y1, max(1.0, seg.height)
    for ln in lines[i + 1 :]:
        if ln.page != seg.page or len(out) == max_lines:
            break
        if ln.y0 - bottom > max_gap * h:
            break
        hits = [s for s in ln.segments if abs(s.x0 - seg.x0) <= 1.5 * h or (s.x0 < seg.x1 and s.x1 > seg.x0)]
        if not hits:
            continue
        best = min(hits, key=lambda s: abs(s.x0 - seg.x0))
        out.append(best)
        bottom = best.y1
    return out
