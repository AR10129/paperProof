"""Baseline parser: PyMuPDF (native text + table finder) + Tesseract OCR + rules.

The bake-off alternative to Docling (ADR-0005). Deterministic, light (no ML
models beyond Tesseract). Ruled tables in images come from OpenCV line
morphology (raster_tables); borderless scanned tables are not recovered.
"""

from __future__ import annotations

import re
import statistics
from importlib.metadata import version

import pymupdf

from paperproof_worker.docproc import tools
from paperproof_worker.parse.ocr import OCR_DPI, Word, ocr_words, render_page, words_to_blocks
from paperproof_worker.parse.raster_tables import erase_lines, find_grids, tables_from_grids
from paperproof_worker.parse.types import (
    BBox,
    PageInput,
    ParsedPage,
    ParserInfo,
    RawBlock,
    RawCell,
    RawSpan,
    RawTable,
    center_in,
    overlap_ratio,
)
from paperproof_worker.parse.versions import HEURISTIC_ADAPTER_VERSION

ADAPTER_VERSION = HEURISTIC_ADAPTER_VERSION

_BULLET = re.compile(
    "^\\s*(?:[\u2022\u00b7\u25aa\u25e6\u2023\u25cf\u25cb\u25a0\u25a1\\-\u2013*]|\\(?[a-z]\\)|\\(?[ivx]{1,4}\\)|[a-z]\\.)\\s+",
    re.IGNORECASE,
)
_KV = re.compile("^\\s*([A-Za-z][\\w #/&().'-]{0,38}?)\\s*[:\uff1a]\\s*(\\S.*)$")


class HeuristicParser:
    name = "pymupdf-tesseract"

    def info(self) -> ParserInfo:
        return ParserInfo(
            name=self.name,
            version=f"pymupdf {version('pymupdf')} / adapter {ADAPTER_VERSION}",
            ocr=tools.tesseract_version(),
            config={
                "ocr_dpi": OCR_DPI,
                "tables": "pymupdf.find_tables(lines_strict|lines) + opencv ruled grids in images",
            },
        )

    def parse(self, pdf_path: str, pages: list[PageInput]) -> list[ParsedPage]:
        out: list[ParsedPage] = []
        with pymupdf.open(pdf_path) as doc:
            body = _body_font_size(doc)
            for p in pages:
                page = doc[p.page_no - 1]
                if p.blank:
                    out.append(ParsedPage(p.page_no, []))
                elif p.page_kind == "scanned":
                    out.append(self._scanned(page, p))
                else:
                    out.append(self._native(page, p, body))
        return out

    # ----------------------------------------------------------- scanned
    def _scanned(self, page: pymupdf.Page, p: PageInput) -> ParsedPage:
        blocks = _ocr_blocks(page, regions=None)
        blocks.sort(key=lambda b: (round(b.bbox[1] / 4), b.bbox[0]))
        return ParsedPage(p.page_no, blocks, ocr_used=True)

    # ------------------------------------------------------ native/mixed
    def _native(self, page: pymupdf.Page, p: PageInput, body: float) -> ParsedPage:
        tables = _find_tables(page)
        words = page.get_text("words", sort=True)
        by_block: dict[int, list[tuple[float, ...]]] = {}
        for w in words:
            by_block.setdefault(int(w[5]), []).append(w)
        blocks: list[RawBlock] = []
        info = page.get_text("dict", sort=True)["blocks"]
        for blk in info:
            if blk.get("type") != 0:
                continue
            lines = blk.get("lines", [])
            text = "\n".join("".join(s["text"] for s in ln["spans"]).strip() for ln in lines).strip()
            if not text:
                continue
            bbox: BBox = tuple(round(v, 2) for v in blk["bbox"])
            if any(overlap_ratio(bbox, t.bbox) > 0.6 for t in tables):
                continue  # the table block carries this text
            spans_src = [s for ln in lines for s in ln["spans"] if s["text"].strip()]
            sizes = [s["size"] for s in spans_src]
            bold = bool(spans_src) and all(s["flags"] & 16 for s in spans_src)
            large = bool(sizes) and max(sizes) >= 1.15 * body
            wb = [w for w in words if center_in(tuple(w[:4]), bbox)]
            blocks.append(
                RawBlock(
                    type=_classify(text, is_large=large, is_bold=bold),
                    text=text,
                    bbox=bbox,
                    spans=[RawSpan(str(w[4]), tuple(round(v, 2) for v in w[:4])) for w in wb],
                )
            )
        ocr_used = False
        if p.page_kind == "mixed":
            ocr_blocks = _ocr_image_regions(page, words)
            blocks.extend(ocr_blocks)
            ocr_used = bool(ocr_blocks)
        for t in tables:
            blocks.append(
                RawBlock(
                    type="table",
                    text=_table_text(t),
                    bbox=t.bbox,
                    spans=[RawSpan(c.text, c.bbox) for c in t.cells if c.bbox and c.text],
                    table=t,
                )
            )
        blocks.sort(key=lambda b: (round(b.bbox[1] / 4), b.bbox[0]))
        return ParsedPage(p.page_no, blocks, ocr_used=ocr_used)


def _classify(text: str, *, is_large: bool, is_bold: bool) -> str:
    first = text.split("\n", 1)[0]
    n_lines = text.count("\n") + 1
    short = len(text) <= 120 and n_lines <= 2
    if short and (is_large or (is_bold and len(text) <= 80)) and not text.rstrip().endswith((".", ",", ";")):
        return "heading"
    if _BULLET.match(first):
        return "list"
    if n_lines == 1 and _KV.match(first) and len(first) <= 100:
        return "kv"
    return "paragraph"


def _body_font_size(doc: pymupdf.Document) -> float:
    weights: dict[float, int] = {}
    for i in range(min(doc.page_count, 10)):
        for blk in doc[i].get_text("dict")["blocks"]:
            for ln in blk.get("lines", []):
                for s in ln["spans"]:
                    k = round(s["size"], 1)
                    weights[k] = weights.get(k, 0) + len(s["text"])
    return max(weights, key=lambda k: weights[k]) if weights else 10.0


def _median_line_height(b: RawBlock) -> float:
    hs = [s.bbox[3] - s.bbox[1] for s in b.spans]
    return statistics.median(hs) if hs else 0.0


def _find_tables(page: pymupdf.Page) -> list[RawTable]:
    out: list[RawTable] = []
    try:
        # lines_strict ignores fill-only rectangles: shaded header cells otherwise
        # add phantom column edges. Fall back to "lines" for tables drawn as fills.
        found = page.find_tables(strategy="lines_strict")
        if not found.tables:
            found = page.find_tables(strategy="lines")
    except Exception:  # the table finder is best-effort on odd vector content
        return out
    for t in found.tables:
        rows = t.extract()
        if not rows or len(rows) < 2 or t.col_count < 2:
            continue
        cells: list[RawCell] = []
        for r, row in enumerate(t.rows):
            for c, cb in enumerate(row.cells):
                if cb is None:
                    continue  # covered by a merged cell
                txt = rows[r][c] if r < len(rows) and c < len(rows[r]) else ""
                cells.append(
                    RawCell(
                        row=r,
                        col=c,
                        text=(txt or "").replace("\n", " ").strip(),
                        bbox=tuple(round(v, 2) for v in cb),
                        is_header=r == 0,
                    )
                )
        _fill_spans(cells, t.row_count, t.col_count)
        out.append(
            RawTable(
                bbox=tuple(round(v, 2) for v in t.bbox),
                cells=cells,
                n_rows=t.row_count,
                n_cols=t.col_count,
                header_rows=1,
            )
        )
    return out


def _fill_spans(cells: list[RawCell], n_rows: int, n_cols: int) -> None:
    """A cell whose right/lower neighbours are missing (None) spans them."""
    have = {(c.row, c.col) for c in cells}
    for c in cells:
        col = c.col + 1
        while col < n_cols and (c.row, col) not in have:
            col += 1
        c.col_span = col - c.col
        row = c.row + 1
        while (
            row < n_rows and (row, c.col) not in have and all((row, k) not in have for k in range(c.col, col))
        ):
            row += 1
        c.row_span = row - c.row


def _table_text(t: RawTable) -> str:
    rows: dict[int, list[RawCell]] = {}
    for c in t.cells:
        rows.setdefault(c.row, []).append(c)
    return "\n".join(" | ".join(c.text for c in sorted(rows[r], key=lambda c: c.col)) for r in sorted(rows))


def _ocr_image_regions(page: pymupdf.Page, native_words: list[tuple[float, ...]]) -> list[RawBlock]:
    """Mixed pages: OCR only inside image areas, dropping words native text already covers."""
    rects = [tuple(i["bbox"]) for i in page.get_image_info() if i["bbox"]]
    if not rects:
        return []
    natives = [(n[0], n[1], n[2], n[3]) for n in native_words]
    return _ocr_blocks(page, regions=rects, skip=natives)


def _ocr_blocks(
    page: pymupdf.Page,
    regions: list[BBox] | None,
    skip: list[BBox] | None = None,
) -> list[RawBlock]:
    """OCR a page (or only `regions`): ruled tables become table blocks, the rest
    paragraphs/headings. Ruling lines are erased first so Tesseract does not read them."""
    img = render_page(page)
    pw, ph = page.rect.width, page.rect.height
    sx, sy = pw / img.width, ph / img.height
    grids, mask = find_grids(img)
    if regions is not None:
        grids = [
            g
            for g in grids
            if any(center_in((g.x0 * sx, g.y0 * sy, g.x1 * sx, g.y1 * sy), r) for r in regions)
        ]
    words: list[Word] = ocr_words(erase_lines(img, mask) if grids else img, pw, ph)
    if regions is not None:
        words = [w for w in words if any(center_in(w.bbox, r) for r in regions)]
    if skip:
        words = [w for w in words if not any(overlap_ratio(w.bbox, n) > 0.5 for n in skip)]
    found, rest = tables_from_grids(grids, words, sx, sy)
    blocks = words_to_blocks(rest)
    heights = [w.bbox[3] - w.bbox[1] for w in words]
    typical = statistics.median(heights) if heights else 0.0
    for b in blocks:
        line_h = _median_line_height(b)
        b.type = _classify(b.text, is_large=typical > 0 and line_h >= 1.3 * typical, is_bold=False)
    for t, tw in found:
        blocks.append(
            RawBlock(
                type="table",
                text=_table_text(t),
                bbox=t.bbox,
                ocr_confidence=round(sum(w.conf for w in tw) / len(tw), 4) if tw else None,
                spans=[RawSpan(w.text, w.bbox, round(w.conf, 4)) for w in tw],
                table=t,
            )
        )
    return blocks
