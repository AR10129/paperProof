"""Ruled tables in page images (scans, photos, table pictures on mixed pages).

Classic morphology: long horizontal / vertical strokes -> grid mask -> table
regions -> row/column edges. Ruling lines are erased before OCR (Tesseract
reads them as garbage glyphs), and OCR words are then assigned to grid cells.
Borderless tables are not detected here; that is a known baseline limit.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image

from paperproof_worker.parse.ocr import Word
from paperproof_worker.parse.types import BBox, RawCell, RawTable


@dataclass
class Grid:
    x0: int
    y0: int
    x1: int
    y1: int
    rows: list[int]  # y edges in px, top to bottom (len = n_rows + 1)
    cols: list[int]  # x edges in px, left to right (len = n_cols + 1)


def _edges(profile: np.ndarray, min_fill: float, merge_px: int) -> list[int]:
    idx = np.flatnonzero(profile >= min_fill)
    if idx.size == 0:
        return []
    groups: list[list[int]] = [[int(idx[0])]]
    for i in idx[1:]:
        if int(i) - groups[-1][-1] <= merge_px:
            groups[-1].append(int(i))
        else:
            groups.append([int(i)])
    return [round(sum(g) / len(g)) for g in groups]


def find_grids(gray: Image.Image) -> tuple[list[Grid], np.ndarray]:
    """Return ruled-table grids and a uint8 mask (255 = ruling-line pixel)."""
    a = np.asarray(gray.convert("L"))
    h, w = a.shape
    bw = cv2.adaptiveThreshold(a, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 25, 15)
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (max(20, w // 25), 1))
    vk = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(15, h // 60)))
    horiz = cv2.morphologyEx(bw, cv2.MORPH_OPEN, hk)
    vert = cv2.morphologyEx(bw, cv2.MORPH_OPEN, vk)
    mask = cv2.dilate(cv2.bitwise_or(horiz, vert), np.ones((3, 3), np.uint8))
    grids: list[Grid] = []
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for c in contours:
        x, y, cw, ch = cv2.boundingRect(c)
        if cw < 0.2 * w or ch < 0.02 * h:
            continue
        hreg = horiz[y : y + ch, x : x + cw] > 0
        vreg = vert[y : y + ch, x : x + cw] > 0
        merge = max(3, round(min(w, h) / 300))
        rows = _edges(hreg.mean(axis=1), 0.5, merge)
        cols = _edges(vreg.mean(axis=0), 0.5, merge)
        if len(rows) < 3 or len(cols) < 3:  # need >= 2 rows and >= 2 columns of cells
            continue
        # Not a table: a frame around (most of) the page, or boxes so tall that they
        # hold paragraphs (framed forms, letterheads). Table rows are a few text lines.
        if cw * ch >= 0.7 * w * h:
            continue
        if max(b - a for a, b in itertools.pairwise(rows)) > 0.2 * h:
            continue
        grids.append(Grid(x, y, x + cw, y + ch, [y + r for r in rows], [x + k for k in cols]))
    return grids, mask


def erase_lines(gray: Image.Image, mask: np.ndarray) -> Image.Image:
    a = np.asarray(gray.convert("L")).copy()
    a[mask > 0] = 255
    return Image.fromarray(a)


def _cell_text(words: list[Word]) -> str:
    words = sorted(words, key=lambda w: (round(w.bbox[1] / 3), w.bbox[0]))
    return " ".join(w.text for w in words)


def tables_from_grids(
    grids: list[Grid], words: list[Word], sx: float, sy: float
) -> tuple[list[tuple[RawTable, list[Word]]], list[Word]]:
    """Assign words (PDF points) to grid cells; returns (table, its words) and the words left over."""
    tables: list[tuple[RawTable, list[Word]]] = []
    used: set[int] = set()
    for g in grids:
        n_rows, n_cols = len(g.rows) - 1, len(g.cols) - 1
        buckets: dict[tuple[int, int], list[Word]] = {}
        for i, wd in enumerate(words):
            cx = (wd.bbox[0] + wd.bbox[2]) / 2 / sx
            cy = (wd.bbox[1] + wd.bbox[3]) / 2 / sy
            if not (g.x0 <= cx <= g.x1 and g.y0 <= cy <= g.y1):
                continue
            r = int(np.searchsorted(g.rows, cy) - 1)
            k = int(np.searchsorted(g.cols, cx) - 1)
            if 0 <= r < n_rows and 0 <= k < n_cols:
                buckets.setdefault((r, k), []).append(wd)
                used.add(i)
        cells: list[RawCell] = []
        for r in range(n_rows):
            for k in range(n_cols):
                ws = buckets.get((r, k), [])
                bbox: BBox = (
                    round(g.cols[k] * sx, 2),
                    round(g.rows[r] * sy, 2),
                    round(g.cols[k + 1] * sx, 2),
                    round(g.rows[r + 1] * sy, 2),
                )
                cells.append(RawCell(r, k, _cell_text(ws), bbox, is_header=r == 0))
        mine = [w for ws in buckets.values() for w in ws]
        tables.append(
            (
                RawTable(
                    bbox=(round(g.x0 * sx, 2), round(g.y0 * sy, 2), round(g.x1 * sx, 2), round(g.y1 * sy, 2)),
                    cells=cells,
                    n_rows=n_rows,
                    n_cols=n_cols,
                    header_rows=1,
                ),
                mine,
            )
        )
    return tables, [w for i, w in enumerate(words) if i not in used]
