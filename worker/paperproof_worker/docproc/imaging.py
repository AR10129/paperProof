"""Page-image analysis and correction: orientation, deskew, perspective, blankness.

All functions take and return Pillow images or numpy arrays; no I/O.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import cv2
import numpy as np
import pytesseract
from PIL import Image

# Untrusted images: refuse decompression bombs (~ 16k x 16k).
Image.MAX_IMAGE_PIXELS = 260_000_000


def to_gray(img: Image.Image) -> np.ndarray:
    return np.asarray(img.convert("L"))


# ------------------------------------------------------------------ blankness


def ink_ratio(gray: np.ndarray) -> float:
    """Fraction of 'ink' pixels after Otsu thresholding (robust to paper tone)."""
    if gray.size == 0:
        return 0.0
    small = (
        cv2.resize(gray, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
        if gray.shape[0] > 800
        else gray
    )
    if int(small.max()) - int(small.min()) < 25:  # flat page: no contrast at all
        return 0.0
    _, bw = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    # Ignore a thin border (scanner edges, punch holes).
    h, w = bw.shape
    m = max(2, int(min(h, w) * 0.03))
    core = bw[m : h - m, m : w - m]
    return float(np.count_nonzero(core)) / max(1, core.size)


def is_blank(gray: np.ndarray, threshold: float = 0.002) -> bool:
    return ink_ratio(gray) < threshold


# ---------------------------------------------------------------- orientation

_OSD_ROT = re.compile(r"Rotate:\s+(\d+)")
_OSD_CONF = re.compile(r"Orientation confidence:\s+([\d.]+)")


@dataclass(frozen=True)
class Orientation:
    rotate: int  # clockwise degrees to apply so the page reads upright
    confidence: float


def detect_orientation(img: Image.Image, min_conf: float = 2.0) -> Orientation:
    """Tesseract OSD. Too little text or low confidence -> assume upright.

    Runs on a <= 1800 px (about 150 DPI for A4) grayscale copy: OSD only needs
    glyph shapes, and at 300 DPI it cost ~3.6 s/page, mostly temp-PNG I/O."""
    small = img.convert("L")
    scale = 1800 / max(small.size)
    if scale < 1:
        small = small.resize(
            (round(small.width * scale), round(small.height * scale)), Image.Resampling.LANCZOS
        )
    try:
        osd = pytesseract.image_to_osd(small, config="--psm 0", timeout=30)
    except (pytesseract.TesseractError, RuntimeError):
        return Orientation(0, 0.0)
    rot = _OSD_ROT.search(osd)
    conf = _OSD_CONF.search(osd)
    r, c = (int(rot.group(1)) % 360 if rot else 0), (float(conf.group(1)) if conf else 0.0)
    if c < min_conf or r not in (90, 180, 270):
        return Orientation(0, c)
    return Orientation(r, c)


def rotate_cw(img: Image.Image, degrees: int) -> Image.Image:
    if degrees % 360 == 0:
        return img
    # PIL rotates counter-clockwise for positive angles.
    return img.rotate(-degrees, expand=True)


# ------------------------------------------------------------------- deskew


def _profile_score(bw: np.ndarray, angle: float) -> float:
    h, w = bw.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    rot = cv2.warpAffine(bw, m, (w, h), flags=cv2.INTER_NEAREST, borderValue=0)
    rows = rot.sum(axis=1, dtype=np.float64)
    return float(np.var(np.diff(rows)))


def estimate_skew(gray: np.ndarray, max_angle: float = 10.0) -> float:
    """Projection-profile deskew: the angle (degrees, CCW positive as in OpenCV)
    that makes text rows sharpest. Coarse 0.5 deg search, then 0.1 deg refine."""
    if gray.size == 0:
        return 0.0
    scale = 1000 / max(gray.shape)
    small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else gray
    _, bw = cv2.threshold(small, 0, 1, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    if np.count_nonzero(bw) < 0.001 * bw.size:
        return 0.0
    coarse = np.arange(-max_angle, max_angle + 1e-9, 0.5)
    best = max(coarse, key=lambda a: _profile_score(bw, float(a)))
    fine = np.arange(best - 0.5, best + 0.5 + 1e-9, 0.1)
    angle = float(max(fine, key=lambda a: _profile_score(bw, float(a))))
    return round(angle, 2)


def deskew(img: Image.Image, angle: float) -> Image.Image:
    """Rotate by `angle` (CCW positive) keeping the canvas size; fills with white."""
    if abs(angle) < 0.05:
        return img
    fill: int | tuple[int, ...] = 255 if img.mode == "L" else (255, 255, 255)
    return img.rotate(angle, resample=Image.Resampling.BICUBIC, expand=False, fillcolor=fill)


# -------------------------------------------------------------- perspective


def find_page_quad(gray: np.ndarray, min_area_ratio: float = 0.3) -> np.ndarray | None:
    """Largest convex 4-corner contour that looks like a sheet of paper on a
    background (phone photos). Returns 4x2 float32 corners or None."""
    h, w = gray.shape
    scale = 800 / max(h, w)
    small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else gray
    s = min(scale, 1.0)
    blur = cv2.GaussianBlur(small, (5, 5), 0)
    edges = cv2.dilate(cv2.Canny(blur, 50, 150), np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    area_total = small.shape[0] * small.shape[1]
    for c in sorted(contours, key=cv2.contourArea, reverse=True)[:5]:
        approx = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)
        area = cv2.contourArea(approx)
        if len(approx) != 4 or not cv2.isContourConvex(approx):
            continue
        if area < min_area_ratio * area_total or area > 0.97 * area_total:
            return None  # largest quad is tiny, or it is the whole frame (already flat)
        quad: np.ndarray = approx.reshape(4, 2).astype(np.float32) / s
        return quad
    return None


def _order(q: np.ndarray) -> np.ndarray:
    s, d = q.sum(axis=1), np.diff(q, axis=1).ravel()
    return np.array([q[np.argmin(s)], q[np.argmin(d)], q[np.argmax(s)], q[np.argmax(d)]], dtype=np.float32)


def warp_quad(img: Image.Image, quad: np.ndarray) -> Image.Image:
    tl, tr, br, bl = _order(quad)
    w = int(max(np.linalg.norm(br - bl), np.linalg.norm(tr - tl)))
    h = int(max(np.linalg.norm(tr - br), np.linalg.norm(tl - bl)))
    dst = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
    m = cv2.getPerspectiveTransform(np.array([tl, tr, br, bl], dtype=np.float32), dst)
    arr = np.asarray(img.convert("RGB"))
    out = cv2.warpPerspective(arr, m, (w, h), flags=cv2.INTER_CUBIC, borderValue=(255, 255, 255))
    return Image.fromarray(out)
