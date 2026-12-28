"""Parser-neutral post-processing: raw pages -> IR v1 dict.

block ids + global reading order, repeated header/footer detection (EDGE_CASES
#10), cross-page table merge on repeated headers (#9), section numbering ->
section_path, language detection (#20), schema validation.
"""

from __future__ import annotations

import json
import os
import re
from functools import cache
from pathlib import Path
from typing import Any

from paperproof_worker.parse.types import PageInput, ParsedPage, ParserInfo, RawBlock, RawCell, RawTable

IR_VERSION = "1.0"
BAND = 0.12  # top/bottom fraction of the page where running headers/footers live


# ------------------------------------------------------------- boilerplate

_DIGITS = re.compile(r"\d+")
_WS = re.compile(r"\s+")


def _norm(text: str) -> str:
    return _WS.sub(" ", _DIGITS.sub("#", text.lower())).strip()


def mark_boilerplate(pages: list[ParsedPage], heights: dict[int, float]) -> None:
    """Same normalized text in the top/bottom band on >= 50% of pages (min 2)."""
    content_pages = [p for p in pages if p.blocks]
    if len(content_pages) < 2:
        return
    seen: dict[tuple[str, str], set[int]] = {}
    for p in content_pages:
        h = heights[p.page_no]
        for b in p.blocks:
            band = "top" if b.bbox[3] <= BAND * h else "bottom" if b.bbox[1] >= (1 - BAND) * h else None
            if band and b.type != "table" and len(b.text) <= 200:
                seen.setdefault((band, _norm(b.text)), set()).add(p.page_no)
    need = max(2, (len(content_pages) + 1) // 2)
    repeated = {k for k, v in seen.items() if len(v) >= need}
    for p in content_pages:
        h = heights[p.page_no]
        for b in p.blocks:
            if b.type in ("header", "footer"):
                b.boilerplate = True
                continue
            band = "top" if b.bbox[3] <= BAND * h else "bottom" if b.bbox[1] >= (1 - BAND) * h else None
            if band and (band, _norm(b.text)) in repeated:
                b.boilerplate = True
                b.type = "header" if band == "top" else "footer"


# ------------------------------------------------------------- table merge


def _header_sig(t: RawTable) -> tuple[str, ...]:
    hdr = sorted((c for c in t.cells if c.row < max(1, t.header_rows)), key=lambda c: (c.row, c.col))
    return tuple(_norm(c.text) for c in hdr)


def _first_row_sig(t: RawTable, n: int) -> tuple[str, ...]:
    cells = sorted((c for c in t.cells if c.row < n), key=lambda c: (c.row, c.col))
    return tuple(_norm(c.text) for c in cells)


def _content(p: ParsedPage) -> list[RawBlock]:
    return [b for b in p.blocks if not b.boilerplate]


def merge_tables(pages: list[ParsedPage]) -> list[tuple[RawTable, list[int], list[RawBlock]]]:
    """Returns merged tables as (table, page_nos, blocks pointing at it).

    A table that ends page p's content merges with the table that starts page
    p+1's content when column counts match and p+1 repeats p's header row(s)."""
    groups: list[tuple[RawTable, list[int], list[RawBlock]]] = []
    open_group: int | None = None  # group whose table ended the previous page
    for p in pages:
        content = _content(p)
        carry, open_group = open_group, None
        for idx, b in enumerate(content):
            if b.type != "table" or b.table is None:
                continue
            if idx == 0 and carry is not None and _try_merge(groups[carry], b, p.page_no):
                gi = carry
            else:
                groups.append((_copy_table(b.table), [p.page_no], [b]))
                gi = len(groups) - 1
            if idx == len(content) - 1:
                open_group = gi
    return groups


def _try_merge(group: tuple[RawTable, list[int], list[RawBlock]], b: RawBlock, page_no: int) -> bool:
    g_table, g_pages, g_blocks = group
    t = b.table
    assert t is not None
    if g_pages[-1] != page_no - 1 or t.n_cols != g_table.n_cols:
        return False
    n_hdr = max(1, g_table.header_rows)
    hdr = _header_sig(g_table)
    if not any(hdr) or _first_row_sig(t, n_hdr) != hdr:
        return False
    offset = g_table.n_rows - n_hdr
    g_table.cells.extend(
        RawCell(c.row + offset, c.col, c.text, c.bbox, c.row_span, c.col_span, False)
        for c in t.cells
        if c.row >= n_hdr  # drop the repeated header row(s)
    )
    g_table.n_rows += t.n_rows - n_hdr
    g_pages.append(page_no)
    g_blocks.append(b)
    return True


def _copy_table(t: RawTable) -> RawTable:
    return RawTable(
        bbox=t.bbox,
        cells=[RawCell(c.row, c.col, c.text, c.bbox, c.row_span, c.col_span, c.is_header) for c in t.cells],
        n_rows=t.n_rows,
        n_cols=t.n_cols,
        header_rows=t.header_rows,
    )


# ----------------------------------------------------------- section paths

_SECTION = re.compile(
    r"^\s*(?:(?:section|article|clause)\s+)?(\d{1,3}(?:\.\d{1,3}){0,4})(?:[.)]|\s)\s*\S", re.IGNORECASE
)
_ARTICLE_ROMAN = re.compile(r"^\s*(?:article|section)\s+([IVXLC]{1,7})\b", re.IGNORECASE)


def section_number(text: str, block_type: str) -> list[str] | None:
    first = text.split("\n", 1)[0]
    if block_type not in ("heading", "paragraph", "list"):
        return None
    m = _ARTICLE_ROMAN.match(first)
    if m:
        return [m.group(1).upper()]
    m = _SECTION.match(first)
    if not m:
        return None
    num = m.group(1)
    if block_type == "paragraph":
        # A bare number followed by lots of text is more likely a quantity/amount line.
        if "." not in num and not re.match(r"^\s*\d{1,3}[.)]\s", first):
            return None
        # "1.5 kg of material ..." / "3.5 tonnes per month": a decimal quantity, not
        # clause 1.5. Clause text starts with a capital letter (or a quote/bracket).
        rest = first[m.end(1) :].lstrip(".) \t")
        if not rest or not (rest[0].isupper() or rest[0] in "\"'(“"):
            return None
    parts = num.split(".")
    return [".".join(parts[: i + 1]) for i in range(len(parts))]


# ---------------------------------------------------------------- language


@cache
def _detector() -> Any:
    from lingua import LanguageDetectorBuilder

    # High-accuracy mode: low-accuracy mode called a plain English invoice Dutch
    # (confidence 1.0) - a terminal false reject. Cost: ~+10 MB RSS, ms per doc.
    return LanguageDetectorBuilder.from_all_languages().build()


# Below this many letters the call is too noisy to reject a document on: "und"
# passes the language gate (a false accept costs a review; a false reject loses the doc).
MIN_LETTERS_FOR_LANGUAGE = 100


def detect_language(text: str) -> tuple[str, float]:
    sample = text[:20000]
    if sum(ch.isalpha() for ch in sample) < MIN_LETTERS_FOR_LANGUAGE:
        return "und", 0.0
    values = _detector().compute_language_confidence_values(sample)
    if not values:
        return "und", 0.0
    top = values[0]
    iso = top.language.iso_code_639_1.name.lower()
    return iso, round(float(top.value), 4)


# ---------------------------------------------------------------- assembly


@cache
def _schema() -> dict[str, Any]:
    base = Path(os.environ.get("PP_SCHEMAS_DIR") or Path(__file__).resolve().parents[3] / "schemas")
    data: dict[str, Any] = json.loads((base / "ir" / "document_ir.v1.json").read_text(encoding="utf-8"))
    return data


def validate_ir(ir: dict[str, Any]) -> None:
    import jsonschema  # not in the browser

    jsonschema.Draft202012Validator(_schema()).validate(ir)


def _bbox(b: tuple[float, float, float, float] | None) -> list[float] | None:
    if b is None:
        return None
    x0, y0, x1, y1 = b
    return [round(min(x0, x1), 2), round(min(y0, y1), 2), round(max(x0, x1), 2), round(max(y0, y1), 2)]


def assemble(
    *,
    document_id: str,
    source_sha256: str,
    normalized_sha256: str,
    parser: ParserInfo,
    pages_in: list[PageInput],
    parsed: list[ParsedPage],
) -> dict[str, Any]:
    """The IR without its language, which takes a large model to tell."""
    heights = {p.page_no: p.height for p in pages_in}
    mark_boilerplate(parsed, heights)
    groups = merge_tables(parsed)
    table_id_of: dict[int, str] = {}
    tables_out: list[dict[str, Any]] = []
    for n, (t, page_nos, blks) in enumerate(groups, start=1):
        tid = f"t{n}"
        for b in blks:
            table_id_of[id(b)] = tid
        # Which page a cell came from: by row ranges of the per-page pieces.
        row_page: list[int] = []
        for b, pno in zip(blks, page_nos, strict=True):
            assert b.table is not None
            rows = b.table.n_rows if not row_page else b.table.n_rows - max(1, t.header_rows)
            row_page.extend([pno] * max(0, rows))
        tables_out.append(
            {
                "table_id": tid,
                "page_nos": page_nos,
                "n_rows": t.n_rows,
                "n_cols": t.n_cols,
                "header_rows": t.header_rows,
                "merged_from": [f"{tid}.p{p}" for p in page_nos] if len(page_nos) > 1 else [],
                "cells": [
                    {
                        "row": c.row,
                        "col": c.col,
                        "row_span": max(1, c.row_span),
                        "col_span": max(1, c.col_span),
                        "text": c.text,
                        "bbox": _bbox(c.bbox),
                        "page_no": row_page[c.row] if c.row < len(row_page) else page_nos[-1],
                        "is_header": c.is_header,
                    }
                    for c in sorted(t.cells, key=lambda c: (c.row, c.col))
                ],
            }
        )

    blocks_out: list[dict[str, Any]] = []
    order = 0
    section: list[str] = []
    for p in parsed:
        for i, b in enumerate(p.blocks):
            if not b.boilerplate:
                sec = section_number(b.text, b.type)
                if sec is not None:
                    section = sec
            blocks_out.append(
                {
                    "block_id": f"p{p.page_no}_b{i:04d}",
                    "page_no": p.page_no,
                    "type": b.type,
                    "text": b.text,
                    "bbox": _bbox(b.bbox),
                    "reading_order": order,
                    "ocr_confidence": b.ocr_confidence,
                    "section_path": [] if b.boilerplate else list(section),
                    "boilerplate": b.boilerplate,
                    "table_id": table_id_of.get(id(b)),
                    "spans": [{"text": s.text, "bbox": _bbox(s.bbox), "conf": s.conf} for s in b.spans],
                }
            )
            order += 1

    ocr_by_page = {p.page_no: p.ocr_used for p in parsed}
    return {
        "ir_version": IR_VERSION,
        "document_id": document_id,
        "source_sha256": source_sha256,
        "normalized_pdf_sha256": normalized_sha256,
        "parser": {
            "name": parser.name,
            "version": parser.version,
            "ocr": parser.ocr,
            "config_hash": parser.config_hash,
        },
        "language": {"code": "und", "confidence": 0.0},
        "pages": [
            {
                "page_no": p.page_no,
                "width": p.width,
                "height": p.height,
                "rotation": p.rotation,
                "page_kind": p.page_kind,
                "deskew_angle": p.deskew_angle,
                "blank": p.blank,
                "ocr_used": ocr_by_page.get(p.page_no, False),
                "image_key": p.image_key,
                "dpi": p.dpi,
            }
            for p in pages_in
        ],
        "blocks": blocks_out,
        "tables": tables_out,
    }


def build_ir(**parts: Any) -> dict[str, Any]:
    ir = assemble(**parts)
    text = [b["text"] for b in ir["blocks"] if not b["boilerplate"] and b["type"] != "table"]
    lang, conf = detect_language("\n".join(text))
    ir["language"] = {"code": lang, "confidence": conf}
    validate_ir(ir)
    return ir
