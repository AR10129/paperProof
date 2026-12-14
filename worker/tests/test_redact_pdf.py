"""The copy for public demos hides what it says it hides (edge case #38)."""

from __future__ import annotations

import io
import shutil

import pymupdf
import pytest
from PIL import Image

from paperproof_worker.docproc.preflight import PDF
from paperproof_worker.tools.redact_pdf import DPI, Leak, _read, check, redact

TEXT = [
    "INVOICE 2024-118",
    "Contact: Jane Miller, jane.miller@example.com",
    "Phone: +1 415 555 0132",
    "IBAN DE89 3704 0044 0532 0130 00",
    "Total due: 1,250.00",
]
SECRET = ("Jane Miller", "jane.miller@example.com", "+1 415 555 0132", "DE89 3704 0044 0532 0130 00")


@pytest.fixture(scope="module")
def pdf() -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page()
    for i, line in enumerate(TEXT):
        page.insert_text((72, 100 + 30 * i), line, fontsize=12)
    # The same name in other words of the page, in capitals and in the metadata.
    page.insert_text((72, 400), "Approved by JANE  MILLER", fontsize=12)
    page.insert_text((72, 430), "Ship to 12 Elm Street", fontsize=12)
    doc.set_metadata({"author": "Jane Miller", "title": "x"})
    return doc


NO_IR: dict = {"blocks": [], "pages": []}


def _boxes(doc: pymupdf.Document, text: str) -> list[pymupdf.Rect]:
    return doc[0].search_for(text)


def test_the_boxes_are_burned_in(pdf) -> None:
    copy, hidden = redact(pdf, NO_IR, ["12 Elm Street"])
    assert set(SECRET) <= {h.strip() for h in hidden}
    with pymupdf.open(stream=copy, filetype="pdf") as out:
        check(copy, NO_IR, hidden)  # no text layer, no metadata
        pix = out[0].get_pixmap(dpi=DPI)
        img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("L")
    f = DPI / 72
    for value in (*SECRET, "JANE  MILLER", "12 Elm Street"):
        (box, *_) = _boxes(pdf, value)
        assert (
            img.crop([int(v * f) + d for v, d in zip(box, (2, 2, -2, -2), strict=True)]).getextrema()[1] < 60
        )
    for value in ("INVOICE 2024-118", "Total due: 1,250.00"):
        (box,) = _boxes(pdf, value)
        assert img.crop([int(v * f) for v in box]).getextrema()[1] > 200, f"{value} was hidden"


def test_the_check_catches_a_leak(pdf) -> None:
    copy, hidden = redact(pdf, NO_IR)
    with pytest.raises(Leak, match="text layer"):
        check(pdf.tobytes(), NO_IR, hidden)
    with pytest.raises(Leak, match="can still be read"):
        check(copy, {"blocks": [{"text": "approved by Jane\nMILLER"}]}, hidden)
    with pymupdf.open(stream=copy, filetype="pdf") as d:
        d.set_metadata({"author": "somebody"})
        with pytest.raises(Leak, match="metadata"):
            check(d.tobytes(), NO_IR, hidden)


@pytest.mark.tools
@pytest.mark.skipif(not all(shutil.which(t) for t in ("qpdf", "tesseract")), reason="tools missing")
def test_nothing_can_be_read_in_the_copy_of_a_scan(pdf) -> None:
    scan = pymupdf.open()
    page = scan.new_page()
    page.insert_image(page.rect, stream=pdf[0].get_pixmap(dpi=200).tobytes("png"))
    norm, ir = _read(scan.tobytes(), PDF, "pymupdf-tesseract")
    copy, hidden = redact(pymupdf.open(stream=norm, filetype="pdf"), ir)
    _, again = _read(copy, PDF, "pymupdf-tesseract")
    check(copy, again, [*hidden, *SECRET])
    text = " ".join(b["text"] for b in again["blocks"])
    assert "Total due" in text and "Miller" not in text
