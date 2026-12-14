"""Make a copy of a document that can be shown in public (edge case #38).

    python -m paperproof_worker.tools.redact_pdf in.pdf out.pdf --hide "12 Elm Street"

Every page becomes a picture with black boxes burned in: no text layer, no metadata, no attachments,
nothing under the boxes to copy out. The copy is then read back like any upload, and is only written
if none of the hidden values can be read in it.

It finds names, addresses of e-mail, phone, account and card numbers. It does not see street addresses,
signatures, faces, logos or what it takes for something else: use --hide, and look at every page before
publishing.
"""

from __future__ import annotations

import argparse
import re
import sys
import tempfile
import unicodedata
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

import pymupdf
from PIL import Image, ImageDraw

from paperproof_worker.docproc.preflight import (
    PDF,
    Limits,
    _add_image_page,
    _pix_to_pil,
    _render,
    run_preflight,
)
from paperproof_worker.parse.runner import run_parse
from paperproof_worker.redact import find

Box = tuple[float, float, float, float]
Line = list[tuple[str, Box]]  # words with their boxes
DPI = 200
PAD_PT = 1.5  # so that no edge of a letter stays visible


class Leak(Exception):
    """Something that should be hidden can still be read."""


def _plain(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s).casefold() if c.isalnum())


def _lines(pdf: pymupdf.Document, ir: dict[str, Any]) -> list[tuple[int, Line]]:
    """What the parser read and, where there is one, the text layer: each may hold words the other lacks."""
    out: list[tuple[int, Line]] = []
    for b in ir["blocks"]:
        spans = [(str(s["text"]), tuple(s["bbox"])) for s in b.get("spans") or [] if s["text"].strip()]
        out.append((b["page_no"], spans or [(str(b["text"]), tuple(b["bbox"]))]))
    for page in pdf:
        by_block: dict[int, Line] = {}
        for x0, y0, x1, y1, word, block, *_ in page.get_text("words"):
            by_block.setdefault(block, []).append((word, (x0, y0, x1, y1)))
        out += [(page.number + 1, words) for words in by_block.values()]
    return out


def _boxes_of(line: Line, ranges: Iterable[tuple[int, int]]) -> list[Box]:
    """The words that a range of " ".join(words) touches, whole. Words side by side share a box:
    the gaps would tell how long each one is."""
    out: list[Box] = []
    for a, b in ranges:
        at = 0
        last: Box | None = None
        for word, box in line:
            if a < at + len(word) and b > at:
                if last and 0 <= box[0] - last[2] < box[3] - box[1] and abs(box[1] - last[1]) < 3:
                    box = (last[0], min(last[1], box[1]), box[2], max(last[3], box[3]))
                    out.pop()
                out.append(box)
                last = box
            at += len(word) + 1
    return out


def _runs(line: Line, values: set[str]) -> list[tuple[int, int]]:
    """Where a value stands, however it is split, spaced or written: "JANE MILLER", "DE89-3704"."""
    chars, where = [], []
    for i, c in enumerate(" ".join(w for w, _ in line)):
        for p in _plain(c):
            chars.append(p)
            where.append(i)
    text = "".join(chars)
    return [
        (where[m.start()], where[m.end() - 1] + 1) for v in values for m in re.finditer(re.escape(v), text)
    ]


def redact(pdf: pymupdf.Document, ir: dict[str, Any], also: Sequence[str] = ()) -> tuple[bytes, list[str]]:
    """The copy, and the values that were hidden in it."""
    lines = _lines(pdf, ir)
    texts = [" ".join(w for w, _ in line) for _, line in lines]
    found = find(texts)
    hidden = {t[s.start : s.end] for t, spans in zip(texts, found, strict=True) for s in spans} | set(also)
    values = {p for v in hidden if len(p := _plain(v)) >= 4}
    boxes: dict[int, list[Box]] = {}
    for (page_no, line), spans in zip(lines, found, strict=True):
        ranges = [(s.start, s.end) for s in spans] + _runs(line, values)
        boxes.setdefault(page_no, []).extend(_boxes_of(line, ranges))

    out = pymupdf.open()
    for page in pdf:
        pix = _render(page, DPI)
        img: Image.Image = _pix_to_pil(pix)
        scale = pix.width / page.rect.width
        draw = ImageDraw.Draw(img)
        for x0, y0, x1, y1 in boxes.get(page.number + 1, []):
            outer = (x0 - PAD_PT, y0 - PAD_PT, x1 + PAD_PT, y1 + PAD_PT)
            draw.rectangle([v * scale for v in outer], 0)
        _add_image_page(out, img, 72 * scale)
    out.set_metadata({})
    out.del_xml_metadata()
    return out.tobytes(garbage=4, deflate=True, no_new_id=True), sorted(hidden)


def _read(data: bytes, mime: str, parser: str) -> tuple[bytes, dict[str, Any]]:
    """The steps of every upload: the normalized file and what is read from it."""
    with tempfile.TemporaryDirectory(prefix="pp-redact-") as tmp:
        (Path(tmp) / "raw").write_bytes(data)
        pre = run_preflight(str(Path(tmp) / "raw"), mime, tmp, Limits())
        keys = ("page_no", "width", "height", "page_kind", "blank", "rotation", "deskew_angle")
        pages = [{k: getattr(p, k) for k in keys} for p in pre.pages]
        norm = Path(tmp) / pre.normalized_pdf
        ir = run_parse(str(norm), pages, parser, "doc_redact", "0" * 64, pre.normalized_sha256)
        return norm.read_bytes(), ir


def check(copy: bytes, ir: dict[str, Any], hidden: Iterable[str]) -> None:
    """Raises Leak if the copy has text or metadata, or a hidden value is read in its pictures."""
    with pymupdf.open(stream=copy, filetype="pdf") as doc:
        if any(page.get_text().strip() or list(page.annots()) for page in doc):
            raise Leak("the copy has a text layer or annotations")
        if doc.embfile_count() or any(
            v for k, v in doc.metadata.items() if k not in ("format", "encryption")
        ):
            raise Leak("the copy has metadata or attachments")
    text = _plain(" ".join(str(b["text"]) for b in ir["blocks"]))
    if left := [v for v in hidden if len(p := _plain(v)) >= 4 and p in text]:
        raise Leak(f"{len(left)} hidden value(s) can still be read")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--hide", action="append", default=[], help="also hide this text; may be repeated")
    ap.add_argument("--parser", default="docling")
    a = ap.parse_args()
    data = a.source.read_bytes()
    mime = PDF if data[:5] == b"%PDF-" else Image.MIME[str(Image.open(a.source).format)]
    norm, ir = _read(data, mime, a.parser)
    with pymupdf.open(stream=norm, filetype="pdf") as pdf:
        copy, hidden = redact(pdf, ir, a.hide)
    if missing := [h for h in a.hide if _plain(h) not in _plain(" ".join(b["text"] for b in ir["blocks"]))]:
        print(f"warning: not found in the document: {missing}", file=sys.stderr)
    _, again = _read(copy, PDF, a.parser)
    try:
        check(copy, again, hidden)
    except Leak as e:
        print(f"not written: {e}", file=sys.stderr)
        return 1
    a.out.write_bytes(copy)
    print(f"{a.out}: {len(hidden)} values hidden. {len(ir['pages'])} pages: look at each before publishing.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
