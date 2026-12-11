"""Scan degradation (ADR-0020): rasterize a PDF and apply scanner/fax artefacts with stored params.

`sample_params(level, rng)` draws an explicit parameter dict; `degrade_pdf(src, dst, params)`
applies exactly those parameters, so a stored dict reproduces the same output bytes.
"""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pymupdf

LEVELS = ("none", "light", "medium", "heavy")
STAMP_WORDS = ("PAID", "RECEIVED", "APPROVED", "COPY", "ENTERED", "FAXED")


def sample_params(level: str, rng: random.Random) -> dict[str, Any] | None:
    if level == "none":
        return None
    k = {"light": 0, "medium": 1, "heavy": 2}[level]

    def pick(lo: tuple[float, float, float], hi: tuple[float, float, float]) -> float:
        return round(rng.uniform(lo[k], hi[k]), 3)

    p: dict[str, Any] = {
        "level": level,
        "seed": rng.randrange(2**31),
        "dpi": rng.choice([(200, 300), (150, 200), (100, 150)][k]),
        "rotation_deg": round(rng.choice([-1, 1]) * pick((0.0, 0.5, 1.5), (0.6, 1.5, 4.0)), 3),
        "shear": round(rng.choice([-1, 1]) * pick((0.0, 0.003, 0.01), (0.003, 0.012, 0.03)), 4),
        "blur_sigma": pick((0.0, 0.5, 0.9), (0.5, 1.0, 1.6)),
        "noise_sigma": pick((0.0, 4.0, 9.0), (4.0, 9.0, 18.0)),
        "salt_pepper": pick((0.0, 0.0005, 0.002), (0.0005, 0.002, 0.008)),
        "jpeg_quality": int(pick((70, 45, 20), (92, 70, 45))),
        "binarize": k == 2 and rng.random() < 0.5,  # fax look
        "stamp": None,
        "fold_y": None,
        "shadow": None,
    }
    if rng.random() < (0.2, 0.35, 0.5)[k]:
        p["stamp"] = {
            "word": rng.choice(STAMP_WORDS),
            "x": round(rng.uniform(0.45, 0.8), 3),
            "y": round(rng.uniform(0.1, 0.7), 3),
            "angle": rng.randint(-30, 30),
            "color": rng.choice([(200, 30, 30), (30, 60, 190), (40, 120, 60)]),
        }
    if rng.random() < (0.1, 0.3, 0.5)[k]:
        p["fold_y"] = round(rng.uniform(0.3, 0.7), 3)
    if rng.random() < (0.1, 0.3, 0.5)[k]:
        p["shadow"] = {
            "edge": rng.choice(["left", "right", "top", "bottom"]),
            "width": round(rng.uniform(0.05, 0.25), 3),
            "strength": round(rng.uniform(0.15, 0.5), 3),
        }
    return p


def _stamp(img: np.ndarray, s: dict[str, Any]) -> np.ndarray:
    h, w = img.shape[:2]
    layer = np.zeros_like(img)
    cx, cy = int(s["x"] * w), int(s["y"] * h)
    scale = w / 1000
    text = s["word"]
    font = cv2.FONT_HERSHEY_DUPLEX
    (tw, th), _ = cv2.getTextSize(text, font, 2.2 * scale, int(4 * scale) or 1)
    color = tuple(int(c) for c in s["color"])
    cv2.rectangle(
        layer,
        (cx - tw // 2 - int(18 * scale), cy - th - int(18 * scale)),
        (cx + tw // 2 + int(18 * scale), cy + int(18 * scale)),
        color,
        max(1, int(5 * scale)),
    )
    cv2.putText(
        layer, text, (cx - tw // 2, cy), font, 2.2 * scale, color, max(1, int(4 * scale)), cv2.LINE_AA
    )
    rot = cv2.getRotationMatrix2D((cx, cy), s["angle"], 1.0)
    layer = cv2.warpAffine(layer, rot, (w, h))
    mask = layer.sum(axis=2) > 0
    out = img.copy()
    out[mask] = (0.35 * img[mask] + 0.65 * layer[mask]).astype(np.uint8)
    return out


def degrade_image(img: np.ndarray, p: dict[str, Any], page_index: int) -> np.ndarray:
    """img: RGB uint8. Deterministic given p and page_index."""
    rng = np.random.default_rng(p["seed"] + page_index)
    h, w = img.shape[:2]
    if p["stamp"] and page_index == 0:
        img = _stamp(img, p["stamp"])
    m = cv2.getRotationMatrix2D((w / 2, h / 2), p["rotation_deg"], 1.0)
    m[0, 1] += p["shear"]
    img = cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_LINEAR, borderValue=(255, 255, 255))
    f = img.astype(np.float32)
    if p["shadow"]:
        sh = p["shadow"]
        ramp = np.ones((h, w), np.float32)
        n = int((w if sh["edge"] in {"left", "right"} else h) * sh["width"])
        grad = np.linspace(1 - sh["strength"], 1, n, dtype=np.float32)
        if sh["edge"] == "left":
            ramp[:, :n] = grad[None, :]
        elif sh["edge"] == "right":
            ramp[:, w - n :] = grad[::-1][None, :]
        elif sh["edge"] == "top":
            ramp[:n, :] = grad[:, None]
        else:
            ramp[h - n :, :] = grad[::-1][:, None]
        f *= ramp[:, :, None]
    if p["fold_y"] is not None:
        y = int(p["fold_y"] * h)
        band = max(2, h // 400)
        f[max(0, y - band) : y + band] *= 0.82
        f[y + band : y + 6 * band] *= 0.94
    if p["blur_sigma"] > 0:
        f = cv2.GaussianBlur(f, (0, 0), p["blur_sigma"]).astype(np.float32)
    if p["noise_sigma"] > 0:
        f += rng.normal(0, p["noise_sigma"], f.shape[:2]).astype(np.float32)[:, :, None]
    img = np.clip(f, 0, 255).astype(np.uint8)
    if p["salt_pepper"] > 0:
        r = rng.random((h, w))
        img[r < p["salt_pepper"] / 2] = 0
        img[r > 1 - p["salt_pepper"] / 2] = 255
    if p["binarize"]:
        g = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
        _, b = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        img = cv2.cvtColor(b, cv2.COLOR_GRAY2RGB)
    return img


def degrade_pdf(src: Path, dst: Path, p: dict[str, Any]) -> int:
    """Write an image-only PDF (no text layer). Returns the page count."""
    out = pymupdf.open()
    with pymupdf.open(src) as doc:
        for i, page in enumerate(doc):
            pix = page.get_pixmap(dpi=p["dpi"], colorspace=pymupdf.csRGB, alpha=False)
            img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
            img = degrade_image(img, p, i)
            ok, jpg = cv2.imencode(
                ".jpg", cv2.cvtColor(img, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, p["jpeg_quality"]]
            )
            if not ok:
                raise RuntimeError("JPEG encode failed")
            np_page = out.new_page(width=page.rect.width, height=page.rect.height)
            np_page.insert_image(np_page.rect, stream=jpg.tobytes())
        n = len(doc)
    out.set_metadata({})
    dst.parent.mkdir(parents=True, exist_ok=True)
    out.save(dst, garbage=3, deflate=True, no_new_id=True)
    out.close()
    return n
