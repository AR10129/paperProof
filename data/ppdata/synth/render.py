"""Layout registry + HTML/PDF rendering (WeasyPrint; Linux only, see ADR-0020)."""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import cache
from pathlib import Path

import jinja2

from ppdata.synth.model import SynthDoc

LAYOUT_DIR = Path(__file__).parent / "layouts"
ACCENTS = ("#1f4e79", "#7a1f3d", "#2f6b3a", "#8a5a00", "#3b3b98", "#00676b", "#555555")


@dataclass(frozen=True)
class Layout:
    name: str
    kind: str  # invoice | purchase_order | claim_form
    cols: tuple[str, ...]
    numbered: bool = False


LAYOUTS: dict[str, Layout] = {
    lay.name: lay
    for lay in (
        Layout("inv_a_classic", "invoice", ("description", "qty", "unit", "amount")),
        Layout("inv_b_banner", "invoice", ("description", "unit", "qty", "amount")),
        Layout("inv_c_serif_letter", "invoice", ("description", "qty", "unit", "amount"), numbered=True),
        Layout("inv_d_boxed", "invoice", ("qty", "description", "unit", "rate", "amount"), numbered=True),
        Layout("inv_e_sidebar", "invoice", ("description", "qty", "unit", "amount")),
        Layout(
            "inv_f_compact_table", "invoice", ("qty", "description", "unit", "rate", "amount"), numbered=True
        ),
        Layout(
            "inv_g_euro_window", "invoice", ("description", "qty", "unit", "rate", "amount"), numbered=True
        ),
        Layout("inv_h_striped", "invoice", ("description", "unit", "qty", "rate", "amount")),
        Layout("inv_i_footer_totals", "invoice", ("description", "qty", "unit", "amount")),
        Layout("inv_j_two_column", "invoice", ("amount", "description", "qty", "unit")),
        Layout("inv_k_ledger", "invoice", ("qty", "description", "unit", "amount"), numbered=True),
        Layout("inv_l_minimal_mono", "invoice", ("description", "qty", "amount")),
        Layout("po_a_standard", "purchase_order", ("description", "qty", "unit", "amount"), numbered=True),
        Layout("po_b_grid", "purchase_order", ("qty", "description", "unit", "rate", "amount")),
        Layout("po_c_claim_medical", "claim_form", ("description", "qty", "amount")),
        Layout("po_d_claim_auto", "claim_form", ("description", "amount")),
        Layout("po_e_claim_dental", "claim_form", ("description", "qty", "amount"), numbered=True),
    )
}


class Formatter:
    def __init__(self, doc: SynthDoc) -> None:
        self.s = doc.style

    def money(self, x: Decimal) -> str:
        return self.s.money(x)

    def num(self, x: Decimal) -> str:
        return self.s.number(x)

    def date(self, d: date) -> str:
        return self.s.date(d)

    def iso(self, s: str) -> str:
        return self.s.date(date.fromisoformat(s))


@cache
def _env() -> jinja2.Environment:
    return jinja2.Environment(
        loader=jinja2.FileSystemLoader(LAYOUT_DIR),
        autoescape=True,
        undefined=jinja2.StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )


def render_html(doc: SynthDoc, layout: Layout, rng: random.Random) -> str:
    page_size = "letter" if doc.style.currency in {"USD", "CAD"} else "A4"
    return (
        _env()
        .get_template(f"{layout.name}.html.j2")
        .render(
            d=doc,
            f=Formatter(doc),
            L=doc.labels,
            cols=layout.cols,
            numbered=layout.numbered,
            accent=rng.choice(ACCENTS),
            page_size=page_size,
        )
    )


def render_pdf(html: str, out: Path) -> int:
    """Write the PDF; returns the page count. Metadata carries no timestamps (deterministic bytes)."""
    import weasyprint  # imported lazily: needs pango (Linux)

    doc = weasyprint.HTML(string=html, base_url=str(LAYOUT_DIR)).render()
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.metadata.created = None
    doc.metadata.modified = None
    doc.write_pdf(out, uncompressed_pdf=False)
    return len(doc.pages)
