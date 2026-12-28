"""Pure-logic tests for preflight and parsing (no qpdf/tesseract/libreoffice needed)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from bakeoff import synth
from paperproof_worker.docproc import imaging
from paperproof_worker.docproc.preflight import _page_kind
from paperproof_worker.ir.models import DocumentIR
from paperproof_worker.parse.postprocess import build_ir, mark_boilerplate, merge_tables, section_number
from paperproof_worker.parse.types import PageInput, ParsedPage, ParserInfo, RawBlock, RawCell, RawTable

H = 842.0


def _page(no: int, blocks: list[RawBlock]) -> ParsedPage:
    return ParsedPage(no, blocks)


def _table(rows: list[list[str]], y0: float = 100) -> RawTable:
    cells = [
        RawCell(r, c, t, (50 + 100 * c, y0 + 20 * r, 150 + 100 * c, y0 + 20 * r + 18), is_header=r == 0)
        for r, row in enumerate(rows)
        for c, t in enumerate(row)
    ]
    return RawTable((50, y0, 450, y0 + 20 * len(rows)), cells, len(rows), len(rows[0]), header_rows=1)


def _tblock(rows: list[list[str]], y0: float = 100) -> RawBlock:
    t = _table(rows, y0)
    return RawBlock("table", "x", t.bbox, table=t)


# ------------------------------------------------------------- page kinds


@pytest.mark.parametrize(
    ("chars", "image_cov", "kind"),
    [
        (2000, 0.0, "native_text"),
        (2000, 0.02, "native_text"),  # a logo
        (2000, 0.08, "mixed"),
        (2000, 0.3, "mixed"),
        (2000, 0.95, "scanned"),  # prior OCR layer over a full-page image: re-OCR
        (0, 0.9, "scanned"),
        (5, 0.5, "scanned"),
        (0, 0.0, "native_text"),  # blank
    ],
)
def test_page_kind_rules(chars: int, image_cov: float, kind: str) -> None:
    assert _page_kind(chars, image_cov) == kind


# ----------------------------------------------------------------- imaging


def _text_image(angle: float) -> Image.Image:
    img = Image.new("L", (1200, 1600), 255)
    d = ImageDraw.Draw(img)
    for y in range(150, 1450, 40):
        d.rectangle((120, y, 1080, y + 14), fill=0)  # text-line-like bars
    return img.rotate(angle, resample=Image.Resampling.BICUBIC, expand=False, fillcolor=255)


@pytest.mark.parametrize("angle", [-7.0, -2.5, 0.0, 3.0, 6.0])
def test_estimate_skew_recovers_angle(angle: float) -> None:
    est = imaging.estimate_skew(imaging.to_gray(_text_image(angle)))
    # Estimate is the correction (opposite sign of the applied rotation).
    assert est == pytest.approx(-angle, abs=0.4)


def test_blank_detection() -> None:
    blank = np.full((1000, 800), 245, dtype=np.uint8)
    noisy_blank = np.clip(blank + np.random.default_rng(1).normal(0, 3, blank.shape), 0, 255).astype(np.uint8)
    assert imaging.is_blank(blank)
    assert imaging.is_blank(noisy_blank)
    assert not imaging.is_blank(imaging.to_gray(_text_image(0)))


def test_find_page_quad_on_photo() -> None:
    import io

    photo = Image.open(io.BytesIO(synth.render_photo(synth.invoice(5), seed=5)))
    quad = imaging.find_page_quad(imaging.to_gray(photo))
    assert quad is not None and quad.shape == (4, 2)
    flat = imaging.warp_quad(photo, quad)
    assert 0.6 < flat.width / flat.height < 0.8  # roughly A4 portrait again


# ------------------------------------------------------------ postprocess


def test_boilerplate_needs_repetition_in_band() -> None:
    pages = [
        _page(
            i,
            [
                RawBlock("paragraph", "ACME Confidential", (50, 20, 300, 35)),
                RawBlock("paragraph", f"Body text {i}", (50, 300, 300, 320)),
                RawBlock("paragraph", f"Page {i} of 3", (50, 810, 200, 825)),
            ],
        )
        for i in (1, 2, 3)
    ]
    mark_boilerplate(pages, {1: H, 2: H, 3: H})
    for p in pages:
        hdr, body, ftr = p.blocks
        assert hdr.boilerplate and hdr.type == "header"
        assert ftr.boilerplate and ftr.type == "footer"  # digits normalized: "Page # of #"
        assert not body.boilerplate


def test_single_page_never_boilerplate() -> None:
    pages = [_page(1, [RawBlock("paragraph", "ACME Confidential", (50, 20, 300, 35))])]
    mark_boilerplate(pages, {1: H})
    assert not pages[0].blocks[0].boilerplate


def test_table_merge_on_repeated_header() -> None:
    hdr = ["Description", "Qty", "Amount"]
    p1 = _page(
        1,
        [
            RawBlock("paragraph", "intro", (50, 60, 300, 80)),
            _tblock([hdr, ["a", "1", "10"], ["b", "2", "20"]]),
        ],
    )
    p2 = _page(
        2, [_tblock([hdr, ["c", "3", "30"]], y0=60), RawBlock("paragraph", "Total: 60", (50, 400, 300, 420))]
    )
    groups = merge_tables([p1, p2])
    assert len(groups) == 1
    table, page_nos, blocks = groups[0]
    assert page_nos == [1, 2] and len(blocks) == 2
    assert table.n_rows == 4
    assert [c.text for c in table.cells if c.row == 3] == ["c", "3", "30"]


def test_table_no_merge_without_repeated_header_or_with_text_between() -> None:
    hdr = ["Description", "Qty", "Amount"]
    p1 = _page(1, [_tblock([hdr, ["a", "1", "10"]])])
    p2 = _page(2, [_tblock([["Other", "Head", "Row"], ["c", "3", "30"]], y0=60)])
    assert len(merge_tables([p1, p2])) == 2
    p3 = _page(
        1, [_tblock([hdr, ["a", "1", "10"]]), RawBlock("paragraph", "Notes after table", (50, 500, 300, 520))]
    )
    p4 = _page(2, [_tblock([hdr, ["c", "3", "30"]], y0=60)])
    assert len(merge_tables([p3, p4])) == 2


@pytest.mark.parametrize(
    ("text", "btype", "path"),
    [
        ("8. Payment", "heading", ["8"]),
        ("8.2 The Customer shall pay", "paragraph", ["8", "8.2"]),
        ("Section 4.1.3 Notices", "heading", ["4", "4.1", "4.1.3"]),
        ("ARTICLE IV Remedies", "heading", ["IV"]),
        ("12 units were delivered", "paragraph", None),  # a quantity, not a clause
        ("1.5 kg of material shall be supplied", "paragraph", None),  # a decimal quantity
        ("3.5 tonnes per month", "paragraph", None),
        ("2.1 Record remedy milestone notice", "paragraph", ["2", "2.1"]),
        ("1.1 liability subcontractor", "list", ["1", "1.1"]),  # list items keep the number
        ("3) Third item", "list", ["3"]),
        ("Invoice No: 3", "kv", None),
    ],
)
def test_section_number(text: str, btype: str, path: list[str] | None) -> None:
    assert section_number(text, btype) == path


def test_build_ir_is_schema_valid_and_round_trips_through_models() -> None:
    pages_in = [PageInput(1, 595, 842, "native_text", False), PageInput(2, 595, 842, "native_text", False)]
    parsed = [
        _page(
            1,
            [
                RawBlock("heading", "1. Definitions", (50, 60, 300, 80)),
                RawBlock(
                    "paragraph",
                    "1.1 The service agreement applies to every invoice issued.",
                    (50, 90, 500, 120),
                ),
            ],
        ),
        _page(
            2,
            [
                RawBlock(
                    "paragraph", "Payment is due within thirty days of the invoice date.", (50, 60, 500, 90)
                ),
                _tblock([["Item", "Qty"], ["Support", "2"]], 200),
            ],
        ),
    ]
    ir = build_ir(
        document_id="doc_1",
        source_sha256="a" * 64,
        normalized_sha256="b" * 64,
        parser=ParserInfo("test", "0", "none", {}),
        pages_in=pages_in,
        parsed=parsed,
    )
    model = DocumentIR.model_validate(ir)
    assert [b.block_id for b in model.blocks] == ["p1_b0000", "p1_b0001", "p2_b0000", "p2_b0001"]
    assert [b.reading_order for b in model.blocks] == [0, 1, 2, 3]
    assert model.blocks[1].section_path == ["1", "1.1"]
    assert model.blocks[2].section_path == ["1", "1.1"]  # inherited
    assert model.blocks[3].table_id == "t1" and model.tables[0].page_nos == [2]
    assert model.language.code in ("en", "und")


def test_synth_ground_truth_merges_multipage_tables() -> None:
    spec = synth.invoice(11, n_items=6, pages=2)
    pieces = spec.tables()
    assert [p for p, _ in pieces] == [1, 2]
    logical = spec.logical_tables()
    assert len(logical) == 1
    assert len(logical[0].rows) == len(pieces[0][1].rows) + len(pieces[1][1].rows) - 1


def test_generated_ir_models_match_schema(tmp_path: Path) -> None:
    """models.py is generated from the schema; fail if someone edits one without the other."""
    root = Path(__file__).resolve().parents[1]
    script = root / "scripts" / "gen_ir_models.sh"
    out = tmp_path / "models.py"
    bash = "bash"
    try:
        subprocess.run([bash, str(script), str(out)], check=True, cwd=root, capture_output=True, timeout=120)
    except (FileNotFoundError, subprocess.CalledProcessError) as e:  # no bash/uv on this runner
        pytest.skip(f"generator unavailable: {e}")
    assert out.read_text(encoding="utf-8") == (root / "paperproof_worker" / "ir" / "models.py").read_text(
        encoding="utf-8"
    ), "run worker/scripts/gen_ir_models.sh and commit the result"
    assert sys.version_info >= (3, 12)


# --------------------------------------------------------------- language


def test_language_detection_short_english_invoice_is_not_dutch() -> None:
    from paperproof_worker.parse.postprocess import detect_language

    text = (
        "Contoso Ltd\nInvoice No: INV-64787\nInvoice Date: 2026-02-05\n"
        "Customer: Contoso Ltd Purchasing\nConfidential payment audit milestone record payment "
        "remedy law dispute supplier subcontractor agreement term invoice.\n"
        "Subtotal: 3,372.66\nTotal Due: 23,270.65"
    )  # low-accuracy lingua called this Dutch with confidence 1.0
    assert detect_language(text)[0] == "en"
    assert detect_language("Total: 12.00") == ("und", 0.0)
    fr = (
        "Le présent contrat est conclu entre les parties pour la livraison des marchandises. "
        "Le fournisseur s'engage à livrer les produits dans les délais convenus et le client "
        "s'engage à payer le prix indiqué sur la facture dans un délai de trente jours."
    )
    assert detect_language(fr)[0] == "fr"


# ---------------------------------------------------------- raster tables


def test_find_grids_recovers_ruled_table_and_assigns_words() -> None:
    from paperproof_worker.parse.ocr import Word
    from paperproof_worker.parse.raster_tables import erase_lines, find_grids, tables_from_grids

    img = Image.new("L", (1200, 1600), 255)
    d = ImageDraw.Draw(img)
    xs, ys = [100, 500, 700, 1100], [300, 360, 420, 480, 540]
    for y in ys:
        d.line([(xs[0], y), (xs[-1], y)], fill=0, width=3)
    for x in xs:
        d.line([(x, ys[0]), (x, ys[-1])], fill=0, width=3)
    d.text((120, 320), "Item", fill=0)
    grids, mask = find_grids(img)
    assert len(grids) == 1
    g = grids[0]
    assert len(g.rows) == 5 and len(g.cols) == 4
    assert all(abs(a - b) <= 4 for a, b in zip(g.rows, ys, strict=True))
    cleaned = np.asarray(erase_lines(img, mask))
    assert cleaned[ys[2], 300] == 255  # ruling erased
    # 1 px == 0.5 pt
    words = [Word("Qty", (300, 195, 320, 205), 0.9, 1, 1, 1), Word("outside", (10, 10, 40, 20), 0.9, 1, 1, 1)]
    found, rest = tables_from_grids(grids, words, 0.5, 0.5)
    table, mine = found[0]
    assert (table.n_rows, table.n_cols) == (4, 3)
    cell = next(c for c in table.cells if c.text == "Qty")
    assert (cell.row, cell.col) == (1, 1) and [w.text for w in mine] == ["Qty"]
    assert [w.text for w in rest] == ["outside"]


def test_find_grids_ignores_plain_text_rules() -> None:
    from paperproof_worker.parse.raster_tables import find_grids

    img = Image.new("L", (1200, 1600), 255)
    d = ImageDraw.Draw(img)
    d.line([(100, 200), (1100, 200)], fill=0, width=3)  # a lone horizontal rule
    d.line([(100, 1400), (1100, 1400)], fill=0, width=3)
    assert find_grids(img)[0] == []


def test_adapter_versions_have_one_source() -> None:
    from paperproof_worker.parse import heuristic, versions

    assert heuristic.ADAPTER_VERSION == versions.HEURISTIC_ADAPTER_VERSION
    assert versions.parser_fingerprint("pymupdf-tesseract").endswith(
        f":adapter={versions.HEURISTIC_ADAPTER_VERSION}"
    )


def test_docling_table_mode_is_in_the_fingerprint(monkeypatch: pytest.MonkeyPatch) -> None:
    from paperproof_worker.parse import versions

    monkeypatch.delenv("PP_DOCLING_TABLE_MODE", raising=False)
    assert versions.docling_table_mode() == "fast"
    fast = versions.parser_fingerprint("docling")
    assert fast.endswith(":tables=fast")
    monkeypatch.setenv("PP_DOCLING_TABLE_MODE", " Accurate ")
    assert versions.parser_fingerprint("docling").endswith(":tables=accurate")
    monkeypatch.setenv("PP_DOCLING_TABLE_MODE", "turbo")
    with pytest.raises(ValueError, match="PP_DOCLING_TABLE_MODE"):
        versions.parser_fingerprint("docling")


def test_find_grids_ignores_page_frames_and_framed_forms() -> None:
    from paperproof_worker.parse.raster_tables import find_grids

    img = Image.new("L", (1240, 1754), 255)
    d = ImageDraw.Draw(img)
    d.rectangle([40, 40, 1200, 1714], outline=0, width=4)  # page frame
    d.line([(40, 600), (1200, 600)], fill=0, width=3)
    d.line([(40, 1200), (1200, 1200)], fill=0, width=3)
    d.line([(620, 40), (620, 1714)], fill=0, width=3)  # two-column layout
    assert find_grids(img)[0] == []

    form = Image.new("L", (1240, 1754), 255)
    d = ImageDraw.Draw(form)
    d.rectangle([100, 200, 1100, 1000], outline=0, width=3)  # a framed box of paragraphs
    d.line([(100, 600), (1100, 600)], fill=0, width=3)
    d.line([(600, 200), (600, 1000)], fill=0, width=3)
    assert find_grids(form)[0] == []


def test_docling_partial_success_is_refused() -> None:
    from types import SimpleNamespace as NS

    from paperproof_worker.parse.docling_parser import IncompleteParse, check_complete

    def result(status: str, *errors: str) -> NS:
        return NS(status=NS(value=status), errors=[NS(error_message=e) for e in errors])

    check_complete(result("success"))
    with pytest.raises(IncompleteParse, match="page 3 failed"):
        check_complete(result("partial_success", "page 3 failed"))
    # An allocation failure must replace the child (Isolated does that on MemoryError).
    with pytest.raises(MemoryError):
        check_complete(result("partial_success", "DefaultCPUAllocator: can't allocate memory: 12"))
    # Seen on 8 GB machines: these did not count as memory failures, so the document was not retried.
    for message in (
        "Unable to allocate 41.6 MiB for an array",
        "Could not allocate bytes object!",
        "x" * 900 + "bad_alloc",
    ):
        with pytest.raises(MemoryError):
            check_complete(result("partial_success", message))


def test_words_that_fit_no_table_cell_are_kept():
    from paperproof_worker.parse.docling_parser import rows_text, unplaced
    from paperproof_worker.parse.types import RawSpan

    spans = [
        RawSpan("Total", (0, 0, 20, 10)),
        RawSpan("9.00", (50, 1, 70, 11)),
        RawSpan("Cash 10.00", (0, 20, 60, 30)),
    ]
    assert unplaced("Total | 9.00\nCash | 10.00", spans) == []
    assert unplaced("Total | 9.00", spans) == [spans[2]]
    assert rows_text(unplaced("", [spans[1], spans[2], spans[0]])) == "Total 9.00\nCash 10.00"


def test_words_docling_left_out_become_blocks_where_they_stand():
    from paperproof_worker.parse.docling_parser import clusters, insert_below
    from paperproof_worker.parse.types import RawBlock, RawSpan

    spans = [
        RawSpan("Gross", (300, 100, 330, 110)),
        RawSpan("Remit", (10, 100, 40, 110)),
        RawSpan("Total", (335, 100, 360, 110)),
        RawSpan("$22,930.00", (300, 114, 360, 124)),
        RawSpan("|", (200, 100, 201, 110)),
    ]
    groups = clusters(spans)
    assert sorted(len(g) for g in groups) == [1, 3]
    blocks = [
        RawBlock(type="paragraph", text="above", bbox=(10, 10, 400, 20)),
        RawBlock(type="paragraph", text="left", bbox=(10, 150, 100, 160)),
        RawBlock(type="paragraph", text="right", bbox=(250, 150, 400, 160)),
    ]
    for g in groups:
        insert_below(blocks, g)
    assert [b.text for b in blocks] == ["above", "Remit", "left", "Gross Total\n$22,930.00", "right"]


def test_text_joined_from_several_places_is_cut_apart():
    from paperproof_worker.parse.docling_parser import split_at

    assert split_at("Total CA$ 23,588.01", [0, 6]) == ["Total", "CA$ 23,588.01"]
    assert split_at("one two three", [0, 4, 8]) == ["one", "two", "three"]
    # "exam-" + "ple text": Docling drops the hyphen, so the recorded start is two too far
    assert split_at("an example text", [0, 9]) == ["an", "example text"]
    assert split_at("whole", [0]) == ["whole"]
    assert split_at("short", [0, 40]) == ["short", ""]
