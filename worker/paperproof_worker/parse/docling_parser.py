"""Docling adapter: DoclingDocument -> parser-neutral pages (ADR-0005).

Docling-specific types stay in this file. OCR is Tesseract (CLI) so both bake-off
contenders share an OCR engine and differ in layout + table structure.
"""

from __future__ import annotations

import os
from importlib.metadata import version
from typing import Any

from paperproof_worker.docproc import tools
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
    return any(s in m for s in ("allocate memory", "bad_alloc", "memoryerror", "out of memory"))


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
    detail = "; ".join(str(e.error_message) for e in res.errors)[:500]
    if out_of_memory(detail):
        raise MemoryError(f"docling {status}: {detail}")
    raise IncompleteParse(f"docling {status}: {detail or 'no detail'}")


class DoclingParser:
    name = "docling"

    def __init__(self) -> None:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import (
            PdfPipelineOptions,
            TableFormerMode,
            TesseractCliOcrOptions,
        )
        from docling.document_converter import DocumentConverter, PdfFormatOption

        self.config: dict[str, Any] = {
            "ocr": "tesseract-cli eng",
            "table_mode": docling_table_mode(),
            "cell_matching": True,
            "threads": int(os.environ.get("PP_DOCLING_THREADS", "2")),
        }
        opts = PdfPipelineOptions(artifacts_path=os.environ.get("PP_DOCLING_ARTIFACTS") or None)
        opts.do_ocr = True
        opts.ocr_options = TesseractCliOcrOptions(lang=["eng"])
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
            ocr=tools.tesseract_version(),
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
                if table is None:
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
            out[pno].blocks.append(
                RawBlock(
                    type=btype,
                    text=text,
                    bbox=bbox,
                    ocr_confidence=ocr_conf,
                    spans=spans,
                    boilerplate=btype in ("header", "footer"),
                )
            )
        return [out[p.page_no] for p in pages]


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
