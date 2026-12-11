from __future__ import annotations

import random
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from ppdata import cases
from ppdata.synth import degrade
from ppdata.synth.model import STYLES, ground_truth, make_claim, make_invoice, q2
from ppdata.synth.render import LAYOUTS, render_html


def test_invoice_arithmetic_and_determinism() -> None:
    for seed in range(200):
        a, b = make_invoice(random.Random(seed)), make_invoice(random.Random(seed))
        assert ground_truth(a) == ground_truth(b)
        assert a.subtotal == sum(ln.amount for ln in a.lines)
        assert a.total == a.subtotal + a.tax_total
        assert a.tax_total == sum(q2(base * r / 100) for r, base, _ in a.tax_breakdown())
        _, gt = ground_truth(a)
        assert Decimal(gt["total_amount"]["amount"]) == a.total
        if a.kind == "credit_note":
            assert a.total < 0


def test_ground_truth_follows_visible_columns() -> None:
    doc = make_invoice(random.Random(3))
    _, full = ground_truth(doc, ("description", "qty", "unit", "rate", "amount"))
    _, slim = ground_truth(doc, ("description", "qty", "amount"))
    assert all("unit_price" in li for li in full["line_items"])
    assert not any("unit_price" in li for li in slim["line_items"])
    assert any("tax_rate" in li for li in full["line_items"]) == doc.mixed_rates


def test_schema_valid_ground_truth(data_root: Path) -> None:
    for seed in range(100):
        rng = random.Random(seed)
        for doc in (make_invoice(rng), make_invoice(rng, purchase_order=True), make_claim(rng)):
            doc_type, gt = ground_truth(doc)
            cases.validate(
                cases.EvalCase(
                    doc_id=f"synthetic:t{seed}",
                    source="synthetic",
                    doc_type=doc_type,  # type: ignore[arg-type]
                    file_path="x.pdf",
                    sha256="0" * 64,
                    ground_truth=gt,
                    gt_quality="synthetic",
                    split="dev",
                )
            )


def test_money_formats() -> None:
    by = {(s.locale, s.date_fmt, s.show_code): s for s in STYLES}
    de = by[("de_DE", "%d.%m.%Y", False)]
    assert de.money(Decimal("1234.5")) == "1.234,50 €"
    assert by[("de_DE", "%d.%m.%Y", True)].money(Decimal("-3")) == "-EUR 3,00"
    assert by[("en_US", "%m/%d/%Y", False)].money(Decimal("1234.5")) == "$1,234.50"
    assert by[("en_CA", "%Y-%m-%d", False)].money(Decimal("7")) == "CA$ 7.00"


def test_every_layout_renders_html_with_the_ground_truth_values() -> None:
    for name, layout in LAYOUTS.items():
        rng = random.Random(name)
        doc = (
            make_claim(rng)
            if layout.kind == "claim_form"
            else make_invoice(rng, purchase_order=layout.kind == "purchase_order")
        )
        html = render_html(doc, layout, rng)
        assert doc.number in html, name
        total = doc.subtotal if layout.kind == "claim_form" else doc.total
        assert doc.style.money(total) in html, name


def test_degradation_params_and_determinism() -> None:
    assert degrade.sample_params("none", random.Random(1)) is None
    p = degrade.sample_params("heavy", random.Random(1))
    assert p is not None and p == degrade.sample_params("heavy", random.Random(1))
    img = np.full((300, 200, 3), 255, np.uint8)
    img[100:120, 20:180] = 0
    a, b = degrade.degrade_image(img, p, 0), degrade.degrade_image(img, p, 0)
    assert np.array_equal(a, b) and not np.array_equal(a, img)


@pytest.mark.render
def test_render_pdf_roundtrip(data_root: Path) -> None:
    pytest.importorskip("weasyprint")
    import pymupdf

    from ppdata.synth.generate import generate_one

    c = generate_one(LAYOUTS["inv_a_classic"], 0, 1, data_root / "synthetic" / "out")
    again = generate_one(LAYOUTS["inv_a_classic"], 0, 1, data_root / "synthetic" / "out2")
    assert c.sha256 == again.sha256  # byte-deterministic
    with pymupdf.open(data_root / c.file_path) as d:
        text = "".join(p.get_text() for p in d)
    if c.meta["page_kind"] == "native":
        assert c.ground_truth["invoice_number"] in text
    else:
        assert text.strip() == ""  # scans carry no text layer
