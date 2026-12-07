"""Preflight core (PIPELINE_CONTRACTS §2). Runs in the isolated child process.

raw file  ->  normalized PDF (every page upright; scanned pages deskewed and
              re-encoded image-only, so every parser OCRs them the same way and
              stale/garbage text layers are dropped)  +  per-page facts  +  page images.
"""

from __future__ import annotations

import hashlib
import io
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pymupdf
from PIL import Image, ImageOps, ImageSequence

from paperproof_worker.docproc import imaging, tools

# MuPDF raises FzErrorBase (an Exception, not a RuntimeError) for damaged content;
# PyMuPDF wraps some of it as RuntimeError/ValueError (FileDataError).
MUPDF_ERRORS: tuple[type[Exception], ...] = (RuntimeError, ValueError, pymupdf.mupdf.FzErrorBase)

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
IMAGES = {"image/png", "image/jpeg", "image/tiff"}

RENDER_DPI = 200  # review UI + OCR input for native renders (contract)
SCAN_DPI = 300  # resolution scanned pages are re-encoded at
MAX_RENDER_SIDE_PX = 6000
MAX_PAGE_SIDE_PT = 200 * 72  # 200 inches: larger is a bomb, not a document
DEFAULT_IMAGE_DPI = 200


class PreflightFail(Exception):
    """Terminal, user-facing failure (maps to a document status)."""

    def __init__(self, doc_status: str, code: str, message: str):
        # All ctor args in .args so the exception pickles back from the isolated child.
        super().__init__(doc_status, code, message)
        self.doc_status, self.code, self.message = doc_status, code, message

    def __str__(self) -> str:
        return self.message


@dataclass
class PageFacts:
    page_no: int
    width: float
    height: float
    rotation: int  # clockwise degrees applied relative to how the input displayed
    deskew_angle: float
    page_kind: str  # native_text | scanned | mixed
    blank: bool
    text_coverage: float
    image_coverage: float
    image_file: str  # rendered PNG name in the out dir


@dataclass
class PreflightOutput:
    normalized_pdf: str  # file name in the out dir
    normalized_sha256: str
    input_kind: str  # pdf | docx | image
    pages: list[PageFacts]
    notes: list[str] = field(default_factory=list)  # e.g. "repaired", "decrypted", "perspective_corrected"

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Limits:
    max_pages: int = 500
    docx_timeout_s: float = 60
    qpdf_timeout_s: float = 60


# ----------------------------------------------------------------- entry point


def run_preflight(raw_path: str, mime: str, out_dir: str, limits: Limits) -> PreflightOutput:
    raw, out = Path(raw_path), Path(out_dir)
    notes: list[str] = []
    if mime == PDF:
        src = _prepare_pdf(raw, out, notes, limits)
        kind = "pdf"
    elif mime == DOCX:
        src = _docx_to_pdf(raw, out, limits)
        kind = "docx"
    elif mime in IMAGES:
        src = _images_to_pdf(raw, out, notes, limits, photo=mime in {"image/png", "image/jpeg"})
        kind = "image"
    else:
        raise PreflightFail("failed_stage", "unsupported_mime", f"unsupported type {mime}")

    try:
        opened = pymupdf.open(src)
    except MUPDF_ERRORS as e:
        raise PreflightFail("failed_corrupt", "unreadable", f"the file could not be opened: {e}"[:300]) from e
    with opened as doc:
        if doc.needs_pass:
            raise PreflightFail(
                "failed_encrypted", "encrypted", "the file is password-protected; upload an unlocked copy"
            )
        if doc.page_count == 0:
            raise PreflightFail("failed_corrupt", "empty_document", "the document has no pages")
        if doc.page_count > limits.max_pages:
            raise PreflightFail(
                "failed_limits",
                "too_many_pages",
                f"{doc.page_count} pages exceeds the limit of {limits.max_pages}",
            )
        normalized = pymupdf.open()
        try:
            facts = [_normalize_page(doc, i, normalized) for i in range(doc.page_count)]
            norm_path = out / "normalized.pdf"
            # no_new_id: byte-identical output for identical input, so the parse
            # idempotency key (normalized sha) is stable across re-deliveries.
            normalized.save(norm_path, garbage=3, deflate=True, no_new_id=True)
        except PreflightFail:
            raise
        except MUPDF_ERRORS as e:  # damaged content
            raise PreflightFail(
                "failed_corrupt", "unreadable_content", f"the PDF content is damaged: {e}"[:300]
            ) from e
        finally:
            normalized.close()

    try:
        _render_pages(norm_path, facts, out)
    except OSError as e:  # scratch space full: a resource limit, not a bad file
        raise PreflightFail("failed_limits", "scratch_full", f"out of scratch space: {e}"[:300]) from e
    except MUPDF_ERRORS as e:
        if "No space left" in str(e):
            raise PreflightFail("failed_limits", "scratch_full", "out of scratch space") from e
        raise PreflightFail(
            "failed_corrupt", "unrenderable", f"a page could not be rendered: {e}"[:300]
        ) from e
    data = norm_path.read_bytes()
    return PreflightOutput(
        normalized_pdf=norm_path.name,
        normalized_sha256=hashlib.sha256(data).hexdigest(),
        input_kind=kind,
        pages=facts,
        notes=notes,
    )


def _render_pages(norm_path: Path, facts: list[PageFacts], out: Path) -> None:
    with pymupdf.open(norm_path) as norm:
        for f in facts:
            page = norm[f.page_no - 1]
            pix = _render(page, RENDER_DPI)
            name = f"page-{f.page_no:04d}.png"
            pix.save(out / name)
            f.image_file = name
            if f.page_kind == "scanned" or f.blank:
                # Final blank decision comes from the render (vector-only pages too).
                f.blank = imaging.is_blank(imaging.to_gray(_pix_to_pil(pix)))


# --------------------------------------------------------------- input -> PDF


def _prepare_pdf(raw: Path, out: Path, notes: list[str], limits: Limits) -> Path:
    try:
        chk = tools.qpdf_check(raw, limits.qpdf_timeout_s)
    except tools.ToolError as e:
        if e.code == "tool_timeout":
            raise PreflightFail(
                "failed_corrupt", "check_timeout", "the PDF could not be checked in time"
            ) from e
        raise
    if chk.needs_password:
        raise PreflightFail(
            "failed_encrypted", "encrypted", "the PDF is password-protected; upload an unlocked copy"
        )
    if chk.clean and not chk.encrypted:
        return raw
    # Errors or recovered damage (warnings): rewrite so every parser gets a clean file.
    fixed = out / "rewritten.pdf"
    if not tools.qpdf_rewrite(raw, fixed, decrypt=chk.encrypted, timeout_s=limits.qpdf_timeout_s * 2):
        raise PreflightFail(
            "failed_corrupt", "unrepairable", f"the PDF is damaged and could not be repaired ({chk.detail})"
        )
    if chk.encrypted:
        notes.append("decrypted")  # owner-password restrictions only; content was readable
    if not chk.clean:
        if not tools.qpdf_check(fixed, limits.qpdf_timeout_s).ok:
            raise PreflightFail(
                "failed_corrupt",
                "unrepairable",
                f"the PDF is damaged and could not be repaired ({chk.detail})",
            )
        notes.append("repaired")
    return fixed


def _docx_to_pdf(raw: Path, out: Path, limits: Limits) -> Path:
    # LibreOffice picks the filter by extension; the upload name is never used.
    src = out / "input.docx"
    src.write_bytes(raw.read_bytes())
    conv = out / "docx"
    conv.mkdir()
    try:
        return tools.docx_to_pdf(src, conv, limits.docx_timeout_s)
    except tools.ToolError as e:
        raise PreflightFail("failed_corrupt", e.code, f"DOCX could not be converted: {e.message}") from e


def _image_dpi(img: Image.Image) -> float:
    dpi = img.info.get("dpi")
    try:
        x = float(dpi[0]) if dpi else 0.0
    except (TypeError, ValueError, IndexError):
        x = 0.0
    return x if 50 <= x <= 1200 else DEFAULT_IMAGE_DPI


def _images_to_pdf(raw: Path, out: Path, notes: list[str], limits: Limits, *, photo: bool) -> Path:
    doc = pymupdf.open()
    try:
        with Image.open(raw) as im:
            n = getattr(im, "n_frames", 1)
            if n > limits.max_pages:
                raise PreflightFail(
                    "failed_limits", "too_many_pages", f"{n} frames exceeds the limit of {limits.max_pages}"
                )
            for frame in ImageSequence.Iterator(im):
                dpi = _image_dpi(frame)
                page_img = ImageOps.exif_transpose(frame.copy())
                if page_img.mode not in ("RGB", "L"):
                    page_img = page_img.convert("RGB")
                if photo:
                    quad = imaging.find_page_quad(imaging.to_gray(page_img))
                    if quad is not None:
                        page_img = imaging.warp_quad(page_img, quad)
                        notes.append("perspective_corrected")
                _add_image_page(doc, page_img, dpi)
    except Image.DecompressionBombError as e:
        raise PreflightFail("failed_limits", "image_too_large", "the image has too many pixels") from e
    except (OSError, SyntaxError) as e:
        raise PreflightFail("failed_corrupt", "bad_image", f"the image could not be decoded: {e}") from e
    path = out / "from-images.pdf"
    doc.save(path, deflate=True)
    doc.close()
    return path


def _add_image_page(doc: pymupdf.Document, img: Image.Image, dpi: float) -> None:
    w_pt, h_pt = img.width * 72 / dpi, img.height * 72 / dpi
    if max(w_pt, h_pt) > MAX_PAGE_SIDE_PT:
        f = MAX_PAGE_SIDE_PT / max(w_pt, h_pt)
        w_pt, h_pt = w_pt * f, h_pt * f
    page = doc.new_page(width=w_pt, height=h_pt)
    buf = io.BytesIO()
    if img.mode == "L" or _is_gray(img):
        img.convert("L").save(buf, format="PNG", optimize=False)
    else:
        img.convert("RGB").save(buf, format="JPEG", quality=90)
    page.insert_image(page.rect, stream=buf.getvalue())


def _is_gray(img: Image.Image) -> bool:
    if img.mode != "RGB":
        return img.mode in ("L", "1")
    a = np.asarray(img.resize((64, 64)), dtype=np.int16)
    spread = np.abs(a[..., 0] - a[..., 1]).mean() + np.abs(a[..., 1] - a[..., 2]).mean()
    return bool(spread < 12)


# ------------------------------------------------------------ page analysis


def _render(page: pymupdf.Page, dpi: int) -> pymupdf.Pixmap:
    zoom = dpi / 72
    side = max(page.rect.width, page.rect.height) * zoom
    if side > MAX_RENDER_SIDE_PX:
        zoom *= MAX_RENDER_SIDE_PX / side
    return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)


def _pix_to_pil(pix: pymupdf.Pixmap) -> Image.Image:
    mode = "L" if pix.n == 1 else "RGB"
    return Image.frombytes(mode, (pix.width, pix.height), pix.samples)


def _coverage(page: pymupdf.Page) -> tuple[int, float, float]:
    """(text chars, text-area ratio, image-area ratio), all in unrotated space."""
    r = page.mediabox if page.rotation else page.rect
    area = max(1.0, r.width * r.height)
    words = page.get_text("words")
    chars = sum(len(w[4]) for w in words)
    text_area = sum(max(0.0, (w[2] - w[0]) * (w[3] - w[1])) for w in words)
    # Union of image rects on a coarse grid (overlaps are common in scans).
    grid = 64
    cells: set[tuple[int, int]] = set()
    for info in page.get_image_info():
        x0, y0, x1, y1 = info["bbox"]
        gx0, gy0 = max(0, int((x0 - r.x0) / r.width * grid)), max(0, int((y0 - r.y0) / r.height * grid))
        gx1, gy1 = (
            min(grid, math.ceil((x1 - r.x0) / r.width * grid)),
            min(grid, math.ceil((y1 - r.y0) / r.height * grid)),
        )
        cells.update((x, y) for x in range(gx0, gx1) for y in range(gy0, gy1))
    return chars, min(1.0, text_area / area), len(cells) / (grid * grid)


def _page_kind(chars: int, image_cov: float) -> str:
    if image_cov >= 0.8:
        return "scanned"  # any text layer here is a prior OCR (possibly garbage): re-OCR
    if chars >= 20:
        # >= 5% images next to real text: OCR those regions (logos are ~1-3%).
        return "native_text" if image_cov < 0.05 else "mixed"
    return "scanned" if image_cov >= 0.15 else "native_text"


def _native_text_angle(page: pymupdf.Page) -> int | None:
    """Dominant text direction in unrotated space, snapped to 0/90/180/270
    (y grows downward, so 90 means lines run top-to-bottom)."""
    votes: dict[int, int] = {}
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            dx, dy = line["dir"]
            a = round(math.degrees(math.atan2(dy, dx)) / 90) * 90 % 360
            n = sum(len(s["text"]) for s in line["spans"])
            votes[a] = votes.get(a, 0) + n
    if not votes or sum(votes.values()) < 20:
        return None
    return max(votes, key=lambda k: votes[k])


def _normalize_page(src: pymupdf.Document, i: int, out: pymupdf.Document) -> PageFacts:
    page = src[i]
    for side in (page.rect.width, page.rect.height):
        if side > MAX_PAGE_SIDE_PT:
            raise PreflightFail("failed_limits", "page_too_large", f"page {i + 1} is larger than 200 inches")
    chars, text_cov, image_cov = _coverage(page)
    kind = _page_kind(chars, image_cov)
    if kind == "native_text" and chars == 0 and image_cov == 0.0 and page.get_cdrawings():
        # No text layer and no images, but vector paths: text converted to outlines
        # (design exports) or a drawn form. Rasterize and OCR instead of calling it blank.
        kind = "scanned"
    display_rot = page.rotation  # how the input currently displays (clockwise)

    if kind == "scanned":
        img = _pix_to_pil(_render(page, SCAN_DPI))  # display orientation
        orient = imaging.detect_orientation(img)
        img = imaging.rotate_cw(img, orient.rotate)
        gray = imaging.to_gray(img)
        angle = imaging.estimate_skew(gray)
        if abs(angle) >= 0.3:
            img = imaging.deskew(img, angle)
        else:
            angle = 0.0
        zoom = img.width / (page.rect.width if orient.rotate in (0, 180) else page.rect.height)
        _add_image_page(out, img, 72 * zoom)
        new = out[-1]
        return PageFacts(
            page_no=i + 1,
            width=round(new.rect.width, 2),
            height=round(new.rect.height, 2),
            rotation=orient.rotate,
            deskew_angle=angle,
            page_kind=kind,
            blank=False,  # set from the final render
            text_coverage=round(text_cov, 4),
            image_coverage=round(image_cov, 4),
            image_file="",
        )

    # Native / mixed: keep vector content and text; bake orientation in.
    angle_unrot = _native_text_angle(page)
    target = display_rot if angle_unrot is None else (-angle_unrot) % 360
    if target == 0:
        out.insert_pdf(src, from_page=i, to_page=i)
        if out[-1].rotation:
            out[-1].set_rotation(0)
    else:
        mb = page.mediabox
        w, h = (mb.width, mb.height) if target in (0, 180) else (mb.height, mb.width)
        new = out.new_page(width=w, height=h)
        # show_pdf_page rotates the source counter-clockwise; we want clockwise `target`.
        new.show_pdf_page(new.rect, src, i, rotate=-target)
    new = out[-1]
    blank = chars == 0 and image_cov == 0.0
    return PageFacts(
        page_no=i + 1,
        width=round(new.rect.width, 2),
        height=round(new.rect.height, 2),
        rotation=(target - display_rot) % 360,
        deskew_angle=0.0,
        page_kind=kind,
        blank=blank,
        text_coverage=round(text_cov, 4),
        image_coverage=round(image_cov, 4),
        image_file="",
    )
