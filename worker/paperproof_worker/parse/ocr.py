"""Tesseract OCR -> words with PDF-point boxes and 0..1 confidences."""

from __future__ import annotations

from dataclasses import dataclass

import pymupdf
import pytesseract
from PIL import Image

from paperproof_worker.parse.types import BBox, RawBlock, RawSpan, union

OCR_DPI = 300


@dataclass
class Word:
    text: str
    bbox: BBox
    conf: float
    block: int
    par: int
    line: int


def render_page(page: pymupdf.Page, dpi: int = OCR_DPI) -> Image.Image:
    zoom = dpi / 72
    side = max(page.rect.width, page.rect.height) * zoom
    if side > 7000:
        zoom *= 7000 / side
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False, colorspace=pymupdf.csGRAY)
    return Image.frombytes("L", (pix.width, pix.height), pix.samples)


def ocr_words(img: Image.Image, page_w: float, page_h: float, lang: str = "eng") -> list[Word]:
    data = pytesseract.image_to_data(
        img, lang=lang, config="--oem 1 --psm 3", output_type=pytesseract.Output.DICT, timeout=300
    )
    sx, sy = page_w / img.width, page_h / img.height
    words: list[Word] = []
    for i, text in enumerate(data["text"]):
        t = (text or "").strip()
        conf = float(data["conf"][i])
        if not t or conf < 0:
            continue
        x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
        words.append(
            Word(
                text=t,
                bbox=(round(x * sx, 2), round(y * sy, 2), round((x + w) * sx, 2), round((y + h) * sy, 2)),
                conf=max(0.0, min(1.0, conf / 100)),
                block=int(data["block_num"][i]),
                par=int(data["par_num"][i]),
                line=int(data["line_num"][i]),
            )
        )
    return words


def words_to_blocks(words: list[Word]) -> list[RawBlock]:
    """Group by Tesseract (block, paragraph); lines joined with newlines."""
    groups: dict[tuple[int, int], list[Word]] = {}
    for w in words:
        groups.setdefault((w.block, w.par), []).append(w)
    blocks: list[RawBlock] = []
    for ws in groups.values():
        lines: dict[int, list[Word]] = {}
        for w in ws:
            lines.setdefault(w.line, []).append(w)
        text = "\n".join(" ".join(x.text for x in lines[k]) for k in sorted(lines))
        blocks.append(
            RawBlock(
                type="paragraph",
                text=text,
                bbox=union([w.bbox for w in ws]),
                ocr_confidence=round(sum(w.conf for w in ws) / len(ws), 4),
                spans=[RawSpan(w.text, w.bbox, round(w.conf, 4)) for w in ws],
            )
        )
    return blocks
