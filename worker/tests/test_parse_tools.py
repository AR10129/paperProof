"""Preflight -> parse -> IR with both parsers on synthetic documents.

EDGE_CASES #9 (cross-page tables), #10 (running headers), #20 (language).
The Docling cases are marked `docling` (need the extra and baked models).
"""

from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path
from typing import Any

import pytest

from bakeoff import synth
from paperproof_worker.docproc.preflight import PDF, Limits, run_preflight
from paperproof_worker.ir.models import DocumentIR
from paperproof_worker.parse.runner import run_parse

pytestmark = [
    pytest.mark.tools,
    pytest.mark.skipif(
        not all(shutil.which(t) for t in ("qpdf", "tesseract")), reason="qpdf/tesseract missing"
    ),
]

HAVE_DOCLING = importlib.util.find_spec("docling") is not None
PARSERS = [
    "pymupdf-tesseract",
    pytest.param(
        "docling", marks=[pytest.mark.docling, pytest.mark.skipif(not HAVE_DOCLING, reason="no docling")]
    ),
]


def parse(tmp_path: Path, data: bytes, parser: str, mime: str = PDF) -> DocumentIR:
    raw = tmp_path / "raw.bin"
    raw.write_bytes(data)
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    pre = run_preflight(str(raw), mime, str(out), Limits())
    pages: list[dict[str, Any]] = [
        {
            "page_no": p.page_no,
            "width": p.width,
            "height": p.height,
            "page_kind": p.page_kind,
            "blank": p.blank,
            "rotation": p.rotation,
            "deskew_angle": p.deskew_angle,
        }
        for p in pre.pages
    ]
    ir = run_parse(str(out / pre.normalized_pdf), pages, parser, "doc_test", "a" * 64, pre.normalized_sha256)
    return DocumentIR.model_validate(ir)


def text_of(ir: DocumentIR) -> str:
    parts = [b.text for b in ir.blocks]
    parts += [c.text for t in ir.tables for c in t.cells]
    return " ".join(parts)


@pytest.mark.parametrize("parser", PARSERS)
def test_native_invoice_text_and_table(tmp_path: Path, parser: str) -> None:
    spec = synth.invoice(21, n_items=5)
    ir = parse(tmp_path, synth.render_native(spec), parser)
    assert spec.meta["invoice_no"] in text_of(ir)
    assert len(ir.tables) == 1
    t = ir.tables[0]
    assert t.n_cols == 4 and t.n_rows == 6  # header + 5 items
    header = [c.text for c in sorted(t.cells, key=lambda c: c.col) if c.row == 0]
    assert header == ["Description", "Qty", "Unit Price", "Amount"]
    tb = [b for b in ir.blocks if b.type == "table"]
    assert tb and tb[0].table_id == t.table_id
    assert all(b.ocr_confidence is None for b in ir.blocks)  # native: no OCR
    assert ir.language.code == "en"


@pytest.mark.parametrize("parser", PARSERS)
def test_scanned_invoice_is_ocred(tmp_path: Path, parser: str) -> None:
    spec = synth.invoice(22, n_items=4)
    ir = parse(tmp_path, synth.render_scanned(spec, seed=22), parser)
    assert ir.pages[0].ocr_used
    assert spec.meta["invoice_no"] in text_of(ir).replace(" ", "")
    confs = [b.ocr_confidence for b in ir.blocks if b.ocr_confidence is not None]
    assert confs and all(0 <= c <= 1 for c in confs)


@pytest.mark.parametrize("parser", PARSERS)
def test_contract_running_header_footer_and_sections(tmp_path: Path, parser: str) -> None:
    spec = synth.contract(23, pages=3)
    ir = parse(tmp_path, synth.render_native(spec), parser)
    boiler = [b for b in ir.blocks if b.boilerplate]
    assert {b.page_no for b in boiler} == {1, 2, 3}
    assert all(b.section_path == [] for b in boiler)
    assert any("CONFIDENTIAL" in b.text for b in boiler)
    sub = [b for b in ir.blocks if b.text.startswith("1.1 ")]
    assert sub and sub[0].section_path == ["1", "1.1"]


@pytest.mark.parametrize("parser", PARSERS)
def test_multipage_table_is_merged(tmp_path: Path, parser: str) -> None:
    spec = synth.invoice(24, n_items=6, pages=2)
    ir = parse(tmp_path, synth.render_native(spec), parser)
    want = spec.logical_tables()[0]
    merged = [t for t in ir.tables if len(t.page_nos) == 2]
    assert merged, [t.page_nos for t in ir.tables]
    assert merged[0].page_nos == [1, 2] and merged[0].n_rows == len(want.rows)
    blocks = [b for b in ir.blocks if b.table_id == merged[0].table_id]
    assert {b.page_no for b in blocks} == {1, 2}


@pytest.mark.parametrize("lang", ["fr", "de"])
def test_language_detection(tmp_path: Path, lang: str) -> None:
    ir = parse(tmp_path, synth.render_native(synth.foreign(lang)), "pymupdf-tesseract")
    assert ir.language.code == lang and ir.language.confidence >= 0.5


def test_blank_page_has_no_blocks(tmp_path: Path) -> None:
    ir = parse(tmp_path, synth.with_blank_page(synth.render_native(synth.invoice(25))), "pymupdf-tesseract")
    assert ir.pages[1].blank and not [b for b in ir.blocks if b.page_no == 2]


def test_outlined_text_is_recovered_by_ocr(tmp_path: Path) -> None:
    spec = synth.invoice(8)
    ir = parse(tmp_path, synth.outlined_text_pdf(spec), "pymupdf-tesseract")
    assert ir.pages[0].ocr_used and not ir.pages[0].blank
    assert spec.meta["invoice_no"] in text_of(ir).replace(" ", "")


@pytest.mark.docling
@pytest.mark.skipif(not HAVE_DOCLING, reason="no docling")
@pytest.mark.parametrize("mode", ["fast", "accurate"])
def test_docling_table_mode_reaches_tableformer(mode: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from docling.datamodel.pipeline_options import TableFormerMode

    from paperproof_worker.parse.docling_parser import DoclingParser

    monkeypatch.setenv("PP_DOCLING_TABLE_MODE", mode)
    p = DoclingParser()
    assert p.pipeline_options.table_structure_options.mode is TableFormerMode(mode)
    assert p.pipeline_options.table_structure_options.mode.value == mode
    assert p.info().version.endswith(f"/ tables {mode}")
