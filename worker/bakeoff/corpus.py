"""The 50-document bake-off corpus (seeded; rebuilt identically on every run)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from bakeoff import synth
from paperproof_worker.docproc.preflight import DOCX, PDF


@dataclass
class Item:
    doc_id: str
    variant: str  # native | scanned | rotated | skewed | mixed | docx | photo | tiff
    mime: str
    data: bytes
    spec: synth.DocSpec
    gt_pages: list[int] | None = None  # None: all pages; photo: [1]


def build() -> list[Item]:
    items: list[Item] = []

    def add(
        variant: str, spec: synth.DocSpec, data: bytes, mime: str = PDF, gt_pages: list[int] | None = None
    ) -> None:
        items.append(Item(f"{variant}-{spec.doc_id}", variant, mime, data, spec, gt_pages))

    for s in range(101, 108):  # 7
        add("native", spec := synth.invoice(s), synth.render_native(spec))
    for s in range(111, 114):  # 3
        add("native", spec := synth.invoice(s, n_items=7, pages=2), synth.render_native(spec))
    for s in range(121, 126):  # 5
        add("native", spec := synth.contract(s, pages=2), synth.render_native(spec))

    for i, s in enumerate(range(131, 137)):  # 6, rising noise
        add("scanned", spec := synth.invoice(s), synth.render_scanned(spec, s, noise=4 + 3 * i))
    for s in range(141, 143):  # 2
        add("scanned", spec := synth.invoice(s, n_items=7, pages=2), synth.render_scanned(spec, s))
    for s in range(151, 155):  # 4
        add("scanned", spec := synth.contract(s, pages=2), synth.render_scanned(spec, s))

    for s, rot in zip(range(161, 164), (90, 180, 270), strict=True):  # 3
        add("rotated", spec := synth.invoice(s), synth.render_scanned(spec, s, rotate=rot))
    for s, sk in zip(range(171, 175), (-7.0, -3.0, 2.5, 6.0), strict=True):  # 4
        add("skewed", spec := synth.contract(s, pages=1), synth.render_scanned(spec, s, skew=sk))

    for s in range(181, 186):  # 5
        add("mixed", spec := synth.invoice(s), synth.render_mixed(spec, s))

    for s in range(191, 194):  # 3
        add("docx", spec := synth.invoice(s), synth.render_docx(spec), DOCX)
    for s in range(195, 197):  # 2
        add("docx", spec := synth.contract(s, pages=2), synth.render_docx(spec), DOCX)

    for s in range(201, 205):  # 4
        add("photo", spec := synth.invoice(s), synth.render_photo(spec, s), "image/jpeg", gt_pages=[1])
    for s in range(211, 213):  # 2
        add("tiff", spec := synth.contract(s, pages=2), synth.tiff_multipage(spec), "image/tiff")

    assert len(items) == 50, len(items)
    return items


def write(items: list[Item], out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    manifest = []
    for it in items:
        ext = {PDF: "pdf", DOCX: "docx", "image/jpeg": "jpg", "image/tiff": "tiff"}[it.mime]
        name = f"{it.doc_id}.{ext}"
        (out / name).write_bytes(it.data)
        manifest.append(
            {
                "doc_id": it.doc_id,
                "variant": it.variant,
                "mime": it.mime,
                "file": name,
                "spec": it.spec.to_json(),
            }
        )
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
