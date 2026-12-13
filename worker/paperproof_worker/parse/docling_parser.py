"""Docling adapter: DoclingDocument -> parser-neutral pages (ADR-0005).

Docling-specific types stay in this file. OCR is RapidOCR (PP-OCRv6 on ONNX Runtime, ADR-0022):
it reads receipt photos that Tesseract cannot, and has no orientation step that turns a correctly
oriented page upside down on a weak guess.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from importlib.metadata import version
from pathlib import Path
from typing import Any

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
    union,
)
from paperproof_worker.parse.versions import DOCLING_ADAPTER_VERSION, docling_table_mode

ADAPTER_VERSION = DOCLING_ADAPTER_VERSION

_LABEL_TO_TYPE = {
    "title": "heading",
    "section_header": "heading",
    "list_item": "list",
    "page_header": "header",
    "page_footer": "footer",
    "key_value_region": "kv",
    "form": "kv",
}
_SKIP = {"picture", "chart"}


class IncompleteParse(RuntimeError):
    """Docling converted only some of the pages."""


def out_of_memory(message: str) -> bool:
    m = message.lower()
    # "Unable to allocate 41.6 MiB" is NumPy, "Could not allocate bytes object!" is Pillow/pybind11.
    phrases = ("allocate memory", "bad_alloc", "memoryerror", "out of memory")
    return any(s in m for s in (*phrases, "unable to allocate", "could not allocate"))


def check_complete(res: Any) -> None:
    """Refuse a partial conversion.

    When a page fails (typically an allocation failure under the child's memory limit), Docling
    returns PARTIAL_SUCCESS with that page empty, and raises_on_error does not raise for it.
    Accepting that would store an IR that silently lacks pages of the document.
    MemoryError makes Isolated replace the child, so the retry starts with a clean one.
    """
    status = str(getattr(res.status, "value", res.status))
    if status == "success":
        return
    full = "; ".join(str(e.error_message) for e in res.errors)
    detail = full[:500]
    if out_of_memory(full):  # a traceback can fill the first 500 characters
        raise MemoryError(f"docling {status}: {detail}")
    raise IncompleteParse(f"docling {status}: {detail or 'no detail'}")


def _rapidocr_models() -> dict[str, str]:
    """The models shipped inside the rapidocr package: the worker has no internet."""
    import rapidocr

    root = Path(rapidocr.__file__).parent / "models"
    names = {
        "det_model_path": "PP-OCRv6_det_small.onnx",
        "rec_model_path": "PP-OCRv6_rec_small.onnx",
        "cls_model_path": "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
    }
    if missing := [n for n in names.values() if not (root / n).is_file()]:
        raise RuntimeError(f"rapidocr {version('rapidocr')} does not ship {', '.join(missing)}")
    return {k: str(root / n) for k, n in names.items()}


class DoclingParser:
    name = "docling"

    def __init__(self) -> None:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import (
            PdfPipelineOptions,
            RapidOcrOptions,
            TableFormerMode,
        )
        from docling.document_converter import DocumentConverter, PdfFormatOption

        self.config: dict[str, Any] = {
            "ocr": "rapidocr PP-OCRv6 small",
            "table_mode": docling_table_mode(),
            "cell_matching": True,
            "threads": int(os.environ.get("PP_DOCLING_THREADS", "2")),
        }
        opts = PdfPipelineOptions(artifacts_path=os.environ.get("PP_DOCLING_ARTIFACTS") or None)
        opts.do_ocr = True
        opts.ocr_options = RapidOcrOptions(**_rapidocr_models())
        opts.do_table_structure = True
        # TableFormerMode values are "fast" / "accurate": map by value, no branch to get wrong.
        opts.table_structure_options.mode = TableFormerMode(self.config["table_mode"])
        self.pipeline_options = opts
        opts.table_structure_options.do_cell_matching = True
        # Keep word/line cells after assembly: they carry spans and OCR confidences.
        opts.generate_parsed_pages = True
        try:
            from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions

            opts.accelerator_options = AcceleratorOptions(
                num_threads=self.config["threads"], device=AcceleratorDevice.CPU
            )
        except ImportError:  # older layout of the options module
            pass
        self._converter = DocumentConverter(
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)}
        )
        self._converter.initialize_pipeline(InputFormat.PDF)  # load models now, not on the first document

    def info(self) -> ParserInfo:
        mode = self.config["table_mode"]
        return ParserInfo(
            name=self.name,
            version=f"docling {version('docling')} / adapter {ADAPTER_VERSION} / tables {mode}",
            ocr=f"rapidocr {version('rapidocr')}",
            config=self.config,
        )

    def parse(self, pdf_path: str, pages: list[PageInput]) -> list[ParsedPage]:
        try:
            res = self._converter.convert(pdf_path, raises_on_error=True)
        except Exception as e:
            if out_of_memory(str(e)):
                raise MemoryError(str(e)[:500]) from e
            raise
        check_complete(res)
        doc = res.document
        heights = {p.page_no: p.height for p in pages}
        cells = _page_cells(res, heights)
        out: dict[int, ParsedPage] = {p.page_no: ParsedPage(p.page_no, []) for p in pages}
        kinds = {p.page_no: p.page_kind for p in pages}
        for pno in out:
            # Docling OCRs bitmap regions; on a scanned page every word came from OCR.
            out[pno].ocr_used = any(c[3] for c in cells.get(pno, [])) or kinds[pno] == "scanned"

        from docling_core.types.doc import ContentLayer

        # Running headers/footers live in the FURNITURE layer, which iterate_items skips by default.
        layers = {ContentLayer.BODY, ContentLayer.FURNITURE}
        for item, _level in doc.iterate_items(included_content_layers=layers):
            label = str(getattr(item, "label", "")).split(".")[-1].lower()
            if label in _SKIP or not getattr(item, "prov", None):
                continue
            prov = item.prov[0]
            pno = int(prov.page_no)
            if pno not in out:
                continue
            bbox = _tl(prov.bbox, heights[pno])
            page_cells = [c for c in cells.get(pno, []) if center_in(c[1], bbox)]
            spans = [RawSpan(t, b, conf) for t, b, conf, _ocr in page_cells]
            ocr_confs = [c[2] for c in page_cells if c[3] and c[2] is not None]
            ocr_conf = round(sum(ocr_confs) / len(ocr_confs), 4) if ocr_confs else None
            if label in ("table", "document_index") and getattr(item, "data", None) is not None:
                table = _table(item, pno, heights[pno])
                lost = unplaced(_table_text(table) if table else "", spans)
                if lost:
                    confs = [s.conf for s in lost if s.conf is not None]
                    out[pno].blocks.append(
                        RawBlock(
                            type="paragraph",
                            text=rows_text(lost),
                            bbox=union([s.bbox for s in lost]),
                            ocr_confidence=round(sum(confs) / len(confs), 4) if confs else None,
                            spans=lost,
                        )
                    )
                if table is None or not any(c.text for c in table.cells):
                    continue
                out[pno].blocks.append(
                    RawBlock(
                        type="table",
                        text=_table_text(table),
                        bbox=bbox,
                        ocr_confidence=ocr_conf,
                        spans=spans,
                        table=table,
                    )
                )
                continue
            text = (getattr(item, "text", "") or "").strip()
            if not text:
                continue
            # List items keep their enumeration ("1.1", "(a)") in .marker, not .text; the
            # clause number is evidence (section_path, citations), so put it back.
            marker = (getattr(item, "marker", "") or "").strip()
            if marker and marker not in "-•·*" and not text.startswith(marker):
                text = f"{marker} {text}"
            btype = _LABEL_TO_TYPE.get(label, "paragraph")
            # Docling joins text set in several places (columns, page breaks) into one item. Each
            # place becomes a block, so that evidence points at the right page and box.
            offset = len(text) - len((item.text or "").strip())
            starts = [int(p.charspan[0]) + offset for p in item.prov]
            for p, part in zip(item.prov, split_at(text, starts), strict=True):
                if (page := out.get(int(p.page_no))) is None:
                    continue
                box = _tl(p.bbox, heights[int(p.page_no)])
                own = [c for c in cells.get(int(p.page_no), []) if center_in(c[1], box)]
                part_spans = [RawSpan(t, b, conf) for t, b, conf, _ocr in own]
                confs = [c[2] for c in own if c[3] and c[2] is not None]
                if not (part or (part := rows_text(part_spans))):
                    continue
                page.blocks.append(
                    RawBlock(
                        type=btype,
                        text=part,
                        bbox=box,
                        ocr_confidence=round(sum(confs) / len(confs), 4) if confs else None,
                        spans=part_spans,
                        boilerplate=btype in ("header", "footer"),
                    )
                )
        for pno, page in out.items():
            boxes = [b.bbox for b in page.blocks]
            free = [c for c in cells.get(pno, []) if not any(center_in(c[1], b) for b in boxes)]
            for group in clusters([RawSpan(t, b, conf) for t, b, conf, _ocr in free]):
                insert_below(page.blocks, group)
        return [out[p.page_no] for p in pages]


def clusters(spans: list[RawSpan]) -> list[list[RawSpan]]:
    """Words that stand close together: up to a line apart, or two line heights on the same line."""
    groups: list[list[RawSpan]] = []
    for s in spans:
        if not re.search(r"\w", s.text):
            continue
        h = s.bbox[3] - s.bbox[1]
        near = (s.bbox[0] - 2 * h, s.bbox[1] - h, s.bbox[2] + 2 * h, s.bbox[3] + h)
        touching = [g for g in groups if any(_overlap(near, o.bbox) for o in g)]
        groups = [g for g in groups if not any(g is t for t in touching)]
        groups.append([*(o for g in touching for o in g), s])
    return groups


def insert_below(blocks: list[RawBlock], spans: list[RawSpan]) -> None:
    """Add words Docling left out of its result as a paragraph where they stand on the page.

    Text inside what Docling takes for a picture is not in its document: on a TV station's invoice
    that was the customer and the total.
    """
    box = union([s.bbox for s in spans])
    confs = [s.conf for s in spans if s.conf is not None]
    at = next(
        (
            i
            for i, b in enumerate(blocks)
            if b.bbox[1] >= box[1] and b.bbox[0] < box[2] and box[0] < b.bbox[2]
        ),
        len(blocks),
    )
    blocks.insert(
        at,
        RawBlock(
            type="paragraph",
            text=rows_text(spans),
            bbox=box,
            ocr_confidence=round(sum(confs) / len(confs), 4) if confs else None,
            spans=spans,
        ),
    )


def _overlap(a: BBox, b: BBox) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def split_at(text: str, starts: list[int]) -> list[str]:
    """Cut a joined text where each piece starts. A word joined across a hyphen is not cut."""
    cuts = [0]
    for at in starts[1:]:
        at = min(max(at, cuts[-1]), len(text))
        while cuts[-1] < at < len(text) and not text[at - 1].isspace():
            at -= 1
        cuts.append(at)
    return [text[a:b].strip() for a, b in zip(cuts, [*cuts[1:], len(text)], strict=True)]


def unplaced(table_text: str, spans: list[RawSpan]) -> list[RawSpan]:
    """Words inside a table region that ended up in no cell.

    Docling drops words that fit no row or column, and can return a table of empty cells. The
    words exist on the page, so they must exist in the IR.
    """
    have = Counter(re.findall(r"\w+", table_text))
    lost: list[RawSpan] = []
    for s in spans:
        tokens = Counter(re.findall(r"\w+", s.text))
        if not tokens:
            continue
        if any(have[t] < n for t, n in tokens.items()):
            lost.append(s)
        else:
            have -= tokens
    return lost


def rows_text(spans: list[RawSpan]) -> str:
    rows: list[list[RawSpan]] = []
    for s in sorted(spans, key=lambda s: (s.bbox[1] + s.bbox[3]) / 2):
        mid = (s.bbox[1] + s.bbox[3]) / 2
        if rows and rows[-1][0].bbox[1] <= mid <= rows[-1][0].bbox[3]:
            rows[-1].append(s)
        else:
            rows.append([s])
    return "\n".join(" ".join(s.text for s in sorted(r, key=lambda s: s.bbox[0])) for r in rows)


def _tl(bb: Any, page_h: float) -> BBox:
    """Docling boxes may be bottom-left origin; IR is top-left."""
    b = bb.to_top_left_origin(page_height=page_h)
    return (round(float(b.l), 2), round(float(b.t), 2), round(float(b.r), 2), round(float(b.b), 2))


def _table(item: Any, pno: int, page_h: float) -> RawTable | None:
    data = item.data
    n_rows, n_cols = int(data.num_rows), int(data.num_cols)
    if n_rows == 0 or n_cols == 0:
        return None
    cells: list[RawCell] = []
    for c in data.table_cells:
        cb = getattr(c, "bbox", None)
        cells.append(
            RawCell(
                row=int(c.start_row_offset_idx),
                col=int(c.start_col_offset_idx),
                text=(c.text or "").replace("\n", " ").strip(),
                bbox=_tl(cb, page_h) if cb is not None else None,
                row_span=max(1, int(c.row_span)),
                col_span=max(1, int(c.col_span)),
                is_header=bool(getattr(c, "column_header", False)),
            )
        )
    header_rows = 0
    while header_rows < n_rows and any(c.row == header_rows and c.is_header for c in cells):
        header_rows += 1
    return RawTable(
        bbox=_tl(item.prov[0].bbox, page_h),
        cells=cells,
        n_rows=n_rows,
        n_cols=n_cols,
        header_rows=header_rows,
    )


def _table_text(t: RawTable) -> str:
    rows: dict[int, list[RawCell]] = {}
    for c in t.cells:
        rows.setdefault(c.row, []).append(c)
    return "\n".join(" | ".join(c.text for c in sorted(rows[r], key=lambda c: c.col)) for r in sorted(rows))


def _page_cells(res: Any, heights: dict[int, float]) -> dict[int, list[tuple[str, BBox, float | None, bool]]]:
    """Word/line cells per page: (text, bbox, confidence, from_ocr). Best effort
    across Docling versions; an empty result only costs spans and OCR confidence."""
    out: dict[int, list[tuple[str, BBox, float | None, bool]]] = {}
    res_pages = list(getattr(res, "pages", []) or [])
    # Page.page_no is 1-based in docling 2.15x and was 0-based in early 2.x.
    base = 1 if any(int(getattr(p, "page_no", 1)) == 0 for p in res_pages) else 0
    for page in res_pages:
        pno = int(getattr(page, "page_no", -1)) + base
        if pno not in heights:
            continue
        parsed = getattr(page, "parsed_page", None)
        raw_cells = (
            getattr(parsed, "word_cells", None)
            or getattr(parsed, "textline_cells", None)
            or getattr(page, "cells", None)
        ) or []
        items: list[tuple[str, BBox, float | None, bool]] = []
        for c in raw_cells:
            text = (getattr(c, "text", "") or "").strip()
            if not text:
                continue
            rect = getattr(c, "rect", None)
            try:
                bb = rect.to_bounding_box() if rect is not None else c.bbox
                box = _tl(bb, heights[pno])
            except AttributeError:
                continue
            conf = getattr(c, "confidence", None)
            from_ocr = bool(getattr(c, "from_ocr", False))
            items.append((text, box, float(conf) if (conf is not None and from_ocr) else None, from_ocr))
        out[pno] = items
    return out
