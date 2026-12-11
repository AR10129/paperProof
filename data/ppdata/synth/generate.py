"""Generate the synthetic set: PDFs + ground truth + eval cases (spec §5.2)."""

from __future__ import annotations

import json
import random
from collections.abc import Iterator
from pathlib import Path

from ppdata import paths
from ppdata.cases import EvalCase
from ppdata.hashing import sha256_file
from ppdata.synth import degrade
from ppdata.synth.model import SynthDoc, ground_truth, make_claim, make_invoice
from ppdata.synth.render import LAYOUTS, Layout, render_html, render_pdf

SOURCE = "synthetic"
# Share of documents per degradation level.
DEGRADATION_MIX = (("none", 0.5), ("light", 0.2), ("medium", 0.2), ("heavy", 0.1))


def doc_seed(base_seed: int, layout: str, index: int) -> int:
    return random.Random(f"{base_seed}:{layout}:{index}").randrange(2**63)


def make_doc(layout: Layout, rng: random.Random) -> SynthDoc:
    if layout.kind == "claim_form":
        return make_claim(rng)
    return make_invoice(rng, purchase_order=layout.kind == "purchase_order")


def _level(rng: random.Random) -> str:
    r, acc = rng.random(), 0.0
    for name, share in DEGRADATION_MIX:
        acc += share
        if r < acc:
            return name
    return "none"


def generate_one(layout: Layout, index: int, base_seed: int, out_dir: Path) -> EvalCase:
    seed = doc_seed(base_seed, layout.name, index)
    rng = random.Random(seed)
    doc = make_doc(layout, rng)
    doc_type, gt = ground_truth(doc, layout.cols)
    stem = f"{layout.name}-{index:04d}"
    native = out_dir / layout.name / f"{stem}.pdf"
    pages = render_pdf(render_html(doc, layout, rng), native)
    params = degrade.sample_params(_level(rng), rng)
    final = native
    if params is not None:
        final = out_dir / layout.name / f"{stem}.scan.pdf"
        degrade.degrade_pdf(native, final, params)
        native.unlink()
    (out_dir / layout.name / f"{stem}.gt.json").write_text(
        json.dumps(
            {"doc_type": doc_type, "ground_truth": gt, "degradation": params}, indent=1, ensure_ascii=False
        ),
        encoding="utf-8",
        newline="\n",
    )
    return EvalCase(
        doc_id=f"{SOURCE}:{stem}",
        source=SOURCE,
        doc_type=doc_type,  # type: ignore[arg-type]
        file_path=paths.rel(final),
        sha256=sha256_file(final),
        ground_truth=gt,
        gt_quality="synthetic",
        split="dev",  # placeholder; splits.build assigns the real split
        meta={
            "layout_id": layout.name,
            "page_kind": "native" if params is None else "scanned",
            "pages": pages,
            "degradation": params,
            "seed": seed,
            "published": None,
            "license": "generated (ours)",
        },
    )


def generate(
    n_per_layout: int, base_seed: int, layouts: list[str] | None = None, out_dir: Path | None = None
) -> Iterator[EvalCase]:
    out = out_dir or paths.synthetic_out_dir()
    for name in layouts or list(LAYOUTS):
        for i in range(n_per_layout):
            yield generate_one(LAYOUTS[name], i, base_seed, out)
