"""Preflight on real files with real tools (qpdf, tesseract, libreoffice).

Runs in the worker test image (`make test-worker-image`); skipped where the tools
are missing. Covers EDGE_CASES #2, 3, 5, 6, 7, 39, 40, 41.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pymupdf
import pytest

from bakeoff import synth
from paperproof_worker.docproc.preflight import DOCX, PDF, Limits, PreflightFail, run_preflight

pytestmark = [
    pytest.mark.tools,
    pytest.mark.skipif(
        not all(shutil.which(t) for t in ("qpdf", "tesseract", "soffice")),
        reason="qpdf/tesseract/soffice missing",
    ),
]


def preflight(tmp_path: Path, data: bytes, mime: str = PDF, **limits: int):
    raw = tmp_path / "raw.bin"
    raw.write_bytes(data)
    out = tmp_path / "out"
    out.mkdir()
    return run_preflight(str(raw), mime, str(out), Limits(**limits)), out


def fail_of(tmp_path: Path, data: bytes, mime: str = PDF, **limits: int) -> PreflightFail:
    with pytest.raises(PreflightFail) as ei:
        preflight(tmp_path, data, mime, **limits)
    return ei.value


def test_native_invoice(tmp_path: Path) -> None:
    res, out = preflight(tmp_path, synth.render_native(synth.invoice(1)))
    assert res.input_kind == "pdf" and len(res.pages) == 1
    p = res.pages[0]
    assert p.page_kind == "native_text" and p.rotation == 0 and not p.blank
    assert (out / p.image_file).exists() and (out / res.normalized_pdf).exists()
    with pymupdf.open(out / res.normalized_pdf) as doc:
        assert "Invoice No" in doc[0].get_text()


def test_scanned_page_is_reencoded_image_only(tmp_path: Path) -> None:
    res, out = preflight(tmp_path, synth.render_scanned(synth.invoice(2), seed=2))
    assert res.pages[0].page_kind == "scanned"
    with pymupdf.open(out / res.normalized_pdf) as doc:
        assert doc[0].get_text().strip() == ""  # image only: every parser OCRs it


@pytest.mark.parametrize("rotate", [90, 180, 270])
def test_rotated_scan_is_turned_upright(tmp_path: Path, rotate: int) -> None:
    res, _ = preflight(tmp_path, synth.render_scanned(synth.contract(3, pages=1), seed=3, rotate=rotate))
    p = res.pages[0]
    assert p.rotation == (360 - rotate) % 360
    assert p.height > p.width  # portrait again


def test_display_rotation_on_native_page_is_baked_in(tmp_path: Path) -> None:
    src = synth.render_native(synth.contract(4, pages=1))
    with pymupdf.open(stream=src, filetype="pdf") as doc:
        doc[0].set_rotation(90)  # displays sideways
        src = doc.tobytes()
    res, out = preflight(tmp_path, src)
    p = res.pages[0]
    assert p.page_kind == "native_text" and p.rotation == 270
    with pymupdf.open(out / res.normalized_pdf) as doc:
        page = doc[0]
        assert page.rotation == 0 and page.rect.height > page.rect.width
        lines = [ln for b in page.get_text("dict")["blocks"] for ln in b.get("lines", [])]
        assert lines and all(abs(ln["dir"][0] - 1) < 0.01 for ln in lines)  # horizontal text, text kept


@pytest.mark.parametrize("skew", [-6.0, 4.0])
def test_skewed_scan_is_deskewed(tmp_path: Path, skew: float) -> None:
    res, _ = preflight(tmp_path, synth.render_scanned(synth.contract(5, pages=1), seed=5, skew=skew))
    assert res.pages[0].deskew_angle == pytest.approx(-skew, abs=0.6)


def test_mixed_page(tmp_path: Path) -> None:
    res, _ = preflight(tmp_path, synth.render_mixed(synth.invoice(6), seed=6))
    assert res.pages[0].page_kind == "mixed"


def test_garbage_text_layer_is_treated_as_scanned(tmp_path: Path) -> None:
    res, out = preflight(tmp_path, synth.garbage_text_layer_pdf())
    assert res.pages[0].page_kind == "scanned"
    with pymupdf.open(out / res.normalized_pdf) as doc:
        assert "x7#q" not in doc[0].get_text()


def test_blank_page_detected(tmp_path: Path) -> None:
    res, _ = preflight(tmp_path, synth.with_blank_page(synth.render_native(synth.invoice(7))))
    assert [p.blank for p in res.pages] == [False, True]


def test_password_protected_pdf(tmp_path: Path) -> None:
    f = fail_of(tmp_path, synth.encrypted_pdf("secret"))
    assert f.doc_status == "failed_encrypted"


def test_owner_password_only_pdf_is_decrypted(tmp_path: Path) -> None:
    res, _ = preflight(tmp_path, synth.encrypted_pdf(None))
    assert "decrypted" in res.notes and res.pages[0].page_kind == "native_text"


def test_broken_xref_is_repaired(tmp_path: Path) -> None:
    res, _ = preflight(tmp_path, synth.broken_xref_pdf())
    assert "repaired" in res.notes and len(res.pages) == 1


def test_truncated_pdf_fails_or_repairs_without_crashing(tmp_path: Path) -> None:
    try:
        res, _ = preflight(tmp_path, synth.truncated_pdf())
    except PreflightFail as f:
        assert f.doc_status == "failed_corrupt"
    else:
        assert "repaired" in res.notes


def test_zero_page_pdf(tmp_path: Path) -> None:
    f = fail_of(tmp_path, synth.zero_page_pdf())
    assert f.doc_status == "failed_corrupt"


def test_page_limit(tmp_path: Path) -> None:
    f = fail_of(tmp_path, synth.render_native(synth.contract(8, pages=3)), max_pages=2)
    assert f.doc_status == "failed_limits" and f.code == "too_many_pages"


def test_docx_is_converted(tmp_path: Path) -> None:
    res, out = preflight(tmp_path, synth.render_docx(synth.invoice(9)), DOCX)
    assert res.input_kind == "docx" and res.pages[0].page_kind == "native_text"
    with pymupdf.open(out / res.normalized_pdf) as doc:
        assert "Invoice No" in doc[0].get_text()


def test_corrupt_docx(tmp_path: Path) -> None:
    f = fail_of(tmp_path, b"PK\x03\x04 this is not a real docx", DOCX)
    assert f.doc_status == "failed_corrupt"


def test_phone_photo_gets_perspective_correction(tmp_path: Path) -> None:
    res, _ = preflight(tmp_path, synth.render_photo(synth.invoice(10), seed=10), "image/jpeg")
    assert res.input_kind == "image" and "perspective_corrected" in res.notes
    p = res.pages[0]
    assert p.page_kind == "scanned" and 0.6 < p.width / p.height < 0.8


def test_multipage_tiff(tmp_path: Path) -> None:
    res, _ = preflight(tmp_path, synth.tiff_multipage(synth.contract(11, pages=2)), "image/tiff")
    assert len(res.pages) == 2 and all(p.page_kind == "scanned" for p in res.pages)


def test_undecodable_image(tmp_path: Path) -> None:
    f = fail_of(tmp_path, b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, "image/png")
    assert f.doc_status == "failed_corrupt"


def test_outlined_text_page_is_ocred_not_blank(tmp_path: Path) -> None:
    """Text as vector outlines: no text layer, no images, but not blank (EDGE_CASES #41)."""
    spec = synth.invoice(8)
    data = synth.outlined_text_pdf(spec)
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        assert doc[0].get_text().strip() == "" and not doc[0].get_images()
    res, _ = preflight(tmp_path, data)
    assert res.pages[0].page_kind == "scanned" and not res.pages[0].blank
