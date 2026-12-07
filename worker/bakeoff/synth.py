"""Seeded synthetic documents with exact ground truth (text + table cells).

Used by the worker tests (fixtures) and the parser bake-off. The fuller M3
generator (Faker + Jinja2 + WeasyPrint + Augraphy, data/synthetic/) supersedes
this for evals; this one only needs PyMuPDF + Pillow + numpy.
"""

from __future__ import annotations

import html
import io
import random
import zipfile
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pymupdf
from PIL import Image, ImageFilter

A4 = (595.0, 842.0)

_WORDS = [
    "service",
    "agreement",
    "payment",
    "delivery",
    "period",
    "invoice",
    "customer",
    "supplier",
    "party",
    "term",
    "notice",
    "obligation",
    "warranty",
    "liability",
    "confidential",
    "information",
    "schedule",
    "fee",
    "renewal",
    "termination",
    "breach",
    "remedy",
    "insurance",
    "subcontractor",
    "deliverable",
    "acceptance",
    "milestone",
    "audit",
    "record",
    "license",
    "property",
    "dispute",
    "arbitration",
    "governing",
    "law",
    "amendment",
    "assignment",
    "force",
    "majeure",
]
_ITEMS = [
    "Consulting hours",
    "Software license",
    "Support plan",
    "Cloud hosting",
    "Data migration",
    "Training session",
    "Hardware lease",
    "Maintenance visit",
    "Security audit",
    "Network setup",
    "Backup storage",
    "Design review",
]
_VENDORS = [
    "Northwind Traders",
    "Contoso Ltd",
    "Fabrikam Inc",
    "Tailspin Toys",
    "Litware Corp",
    "Adatum Group",
]


@dataclass
class Table:
    rows: list[list[str]]  # rows[0] is the header
    header_rows: int = 1


@dataclass
class Block:
    kind: str  # heading | paragraph | kv | table
    text: str = ""
    table: Table | None = None


@dataclass
class PageSpec:
    blocks: list[Block]
    header: str | None = None  # running header text
    footer: str | None = None  # running footer text


@dataclass
class DocSpec:
    doc_id: str
    family: str
    pages: list[PageSpec]
    lang: str = "en"
    meta: dict[str, Any] = field(default_factory=dict)

    # ---------------------------------------------------------- ground truth
    def page_words(self, page_index: int, *, include_boilerplate: bool = True) -> list[str]:
        p = self.pages[page_index]
        words: list[str] = []
        if include_boilerplate and p.header:
            words += p.header.split()
        for b in p.blocks:
            if b.table:
                for row in b.table.rows:
                    for cell in row:
                        words += cell.split()
            else:
                words += b.text.split()
        if include_boilerplate and p.footer:
            words += p.footer.split()
        return words

    def words(self) -> list[str]:
        return [w for i in range(len(self.pages)) for w in self.page_words(i)]

    def tables(self) -> list[tuple[int, Table]]:
        """(page_no, table) per page piece, before cross-page merging."""
        return [(i + 1, b.table) for i, p in enumerate(self.pages) for b in p.blocks if b.table]

    def logical_tables(self) -> list[Table]:
        """Tables after merging pieces whose next page repeats the header."""
        out: list[Table] = []
        prev_page, prev = -1, None
        for page_no, t in self.tables():
            if prev is not None and page_no == prev_page + 1 and t.rows[0] == prev.rows[0]:
                prev.rows.extend(t.rows[1:])
            else:
                prev = Table([list(r) for r in t.rows], t.header_rows)
                out.append(prev)
            prev_page = page_no
        return out

    def to_json(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "family": self.family,
            "lang": self.lang,
            "meta": self.meta,
            "pages": [
                {
                    "header": p.header,
                    "footer": p.footer,
                    "blocks": [
                        {"kind": b.kind, "text": b.text, "rows": b.table.rows if b.table else None}
                        for b in p.blocks
                    ],
                }
                for p in self.pages
            ],
        }


# ------------------------------------------------------------- generators


def _sentence(rng: random.Random, n: int) -> str:
    words = [rng.choice(_WORDS) for _ in range(n)]
    return " ".join(words).capitalize() + "."


def _money(rng: random.Random, lo: float, hi: float) -> str:
    return f"{rng.uniform(lo, hi):,.2f}"


def invoice(seed: int, n_items: int | None = None, pages: int = 1) -> DocSpec:
    rng = random.Random(seed)
    vendor = rng.choice(_VENDORS)
    inv_no = f"INV-{rng.randint(10000, 99999)}"
    n_items = n_items or rng.randint(4, 9)
    header = ["Description", "Qty", "Unit Price", "Amount"]
    rows = []
    for _ in range(n_items * pages):
        qty = rng.randint(1, 40)
        unit = rng.uniform(10, 900)
        rows.append([rng.choice(_ITEMS), str(qty), f"{unit:,.2f}", f"{qty * unit:,.2f}"])
    per_page = max(1, len(rows) // pages)
    specs: list[PageSpec] = []
    for p in range(pages):
        chunk = rows[p * per_page : (p + 1) * per_page] if p < pages - 1 else rows[p * per_page :]
        blocks: list[Block] = []
        if p == 0:
            blocks += [
                Block("heading", f"{vendor}"),
                Block("kv", f"Invoice No: {inv_no}"),
                Block("kv", f"Invoice Date: 2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"),
                Block("kv", f"Customer: {rng.choice(_VENDORS)} Purchasing"),
                Block("paragraph", _sentence(rng, 14)),
            ]
        blocks.append(Block("table", table=Table([header, *chunk])))
        if p == pages - 1:
            blocks += [
                Block("kv", f"Subtotal: {_money(rng, 1000, 20000)}"),
                Block("kv", f"Total Due: {_money(rng, 1000, 25000)}"),
            ]
        specs.append(PageSpec(blocks, footer=f"{vendor} - {inv_no}" if pages > 1 else None))
    fam = "invoice_multipage" if pages > 1 else "invoice"
    return DocSpec(f"{fam}-{seed}", fam, specs, meta={"vendor": vendor, "invoice_no": inv_no})


def contract(seed: int, pages: int = 3) -> DocSpec:
    rng = random.Random(seed)
    title = rng.choice(["Master Services Agreement", "Supply Agreement", "Consulting Agreement"])
    specs: list[PageSpec] = []
    sec = 1
    for p in range(pages):
        blocks: list[Block] = []
        if p == 0:
            blocks.append(Block("heading", title.upper()))
            blocks.append(Block("paragraph", _sentence(rng, 25)))
        for _ in range(2):
            blocks.append(
                Block(
                    "heading", f"{sec}. {rng.choice(_WORDS).capitalize()} {rng.choice(_WORDS).capitalize()}"
                )
            )
            for sub in range(1, rng.randint(2, 3) + 1):
                blocks.append(Block("paragraph", f"{sec}.{sub} {_sentence(rng, rng.randint(25, 45))}"))
            sec += 1
        specs.append(PageSpec(blocks, header=f"CONFIDENTIAL {title}", footer=f"Page {p + 1} of {pages}"))
    return DocSpec(f"contract-{seed}", "contract", specs, meta={"title": title, "sections": sec - 1})


_FR = (
    "Le présent contrat est conclu entre les parties pour une durée de deux ans. Le fournisseur "
    "s'engage à livrer les marchandises dans un délai de trente jours à compter de la commande. "
    "Les paiements sont effectués par virement bancaire à la fin de chaque mois."
)
_DE = (
    "Dieser Vertrag wird zwischen den Parteien für eine Dauer von zwei Jahren geschlossen. Der "
    "Lieferant verpflichtet sich, die Waren innerhalb von dreißig Tagen nach der Bestellung zu liefern. "
    "Die Zahlungen erfolgen am Ende jedes Monats per Banküberweisung."
)


def foreign(lang: str) -> DocSpec:
    text = {"fr": _FR, "de": _DE}[lang]
    return DocSpec(
        f"foreign-{lang}",
        "foreign",
        [
            PageSpec(
                [
                    Block("heading", "Contrat" if lang == "fr" else "Vertrag"),
                    Block("paragraph", text),
                    Block("paragraph", text),
                ]
            )
        ],
        lang=lang,
    )


# ------------------------------------------------------------- rendering

_CSS = """
body { font-family: sans-serif; font-size: 10pt; }
h1 { font-size: 16pt; font-weight: bold; margin: 0 0 8pt 0; }
p { margin: 0 0 6pt 0; }
table { border-collapse: collapse; width: 100%; margin: 6pt 0; }
th, td { border: 0.6pt solid #000; padding: 2pt 4pt; font-size: 9pt; }
th { font-weight: bold; background: #ddd; }
"""


def _page_html(p: PageSpec) -> str:
    parts: list[str] = []
    for b in p.blocks:
        if b.kind == "heading":
            parts.append(f"<h1>{html.escape(b.text)}</h1>")
        elif b.kind == "table" and b.table:
            head = "".join(f"<th>{html.escape(c)}</th>" for c in b.table.rows[0])
            body = "".join(
                "<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in r) + "</tr>" for r in b.table.rows[1:]
            )
            parts.append(f"<table><tr>{head}</tr>{body}</table>")
        else:
            parts.append(f"<p>{html.escape(b.text)}</p>")
    return "".join(parts)


def render_native(spec: DocSpec) -> bytes:
    doc = pymupdf.open()
    for p in spec.pages:
        page = doc.new_page(width=A4[0], height=A4[1])
        if p.header:
            page.insert_htmlbox(pymupdf.Rect(50, 20, 545, 45), f"<p>{html.escape(p.header)}</p>", css=_CSS)
        page.insert_htmlbox(pymupdf.Rect(50, 60, 545, 790), _page_html(p), css=_CSS)
        if p.footer:
            page.insert_htmlbox(pymupdf.Rect(50, 805, 545, 830), f"<p>{html.escape(p.footer)}</p>", css=_CSS)
    data: bytes = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return data


def _page_images(pdf: bytes, dpi: int) -> list[Image.Image]:
    out = []
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        for page in doc:
            pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
            out.append(Image.frombytes("L", (pix.width, pix.height), pix.samples))
    return out


def degrade(
    img: Image.Image, rng: random.Random, *, noise: float = 8.0, blur: float = 0.5, quality: int = 70
) -> Image.Image:
    """Cheap scan degradation (Augraphy arrives with the M3 generator)."""
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    arr = np.asarray(img, dtype=np.float32)
    nprng = np.random.default_rng(rng.randint(0, 2**31))
    arr = np.clip(arr + nprng.normal(0, noise, arr.shape), 0, 255).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="JPEG", quality=quality)
    return Image.open(io.BytesIO(buf.getvalue())).convert("L")


def images_to_pdf(images: list[Image.Image], dpi: int, rotate_display: int = 0) -> bytes:
    doc = pymupdf.open()
    for img in images:
        page = doc.new_page(width=img.width * 72 / dpi, height=img.height * 72 / dpi)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
        page.insert_image(page.rect, stream=buf.getvalue())
        if rotate_display:
            page.set_rotation(rotate_display)
    data: bytes = doc.tobytes(deflate=True)
    doc.close()
    return data


def render_scanned(
    spec: DocSpec, seed: int, *, dpi: int = 200, rotate: int = 0, skew: float = 0.0, noise: float = 8.0
) -> bytes:
    """Rendered -> (rotated by `rotate` clockwise, skewed by `skew` degrees) -> degraded image PDF."""
    rng = random.Random(seed)
    imgs = []
    for img in _page_images(render_native(spec), dpi):
        if skew:
            img = img.rotate(skew, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255)
        if rotate:
            img = img.rotate(-rotate, expand=True)
        imgs.append(degrade(img, rng, noise=noise))
    return images_to_pdf(imgs, dpi)


def render_mixed(spec: DocSpec, seed: int, dpi: int = 200) -> bytes:
    """Native text, except tables, which are pasted in as scanned images (a common
    'printed statement with a scanned attachment' shape)."""
    rng = random.Random(seed)
    doc = pymupdf.open()
    for p in spec.pages:
        page = doc.new_page(width=A4[0], height=A4[1])
        y = 60.0
        for b in p.blocks:
            if b.table:
                tmp = DocSpec("t", "t", [PageSpec([b])])
                img = _page_images(render_native(tmp), dpi)[0]
                arr = np.asarray(img)
                rows = np.where(arr.min(axis=1) < 200)[0]
                cols = np.where(arr.min(axis=0) < 200)[0]
                img = img.crop(
                    (int(cols.min()) - 4, int(rows.min()) - 4, int(cols.max()) + 4, int(rows.max()) + 4)
                )
                img = degrade(img, rng, noise=5)
                h = img.height * 72 / dpi
                w = img.width * 72 / dpi
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                page.insert_image(pymupdf.Rect(50, y, 50 + w, y + h), stream=buf.getvalue())
                y += h + 10
            else:
                css_tag = "h1" if b.kind == "heading" else "p"
                spare, _ = page.insert_htmlbox(
                    pymupdf.Rect(50, y, 545, 790), f"<{css_tag}>{html.escape(b.text)}</{css_tag}>", css=_CSS
                )
                y = 790 - spare + 4
    data: bytes = doc.tobytes(deflate=True)
    doc.close()
    return data


def render_photo(spec: DocSpec, seed: int) -> bytes:
    """Page 1 photographed: page on a dark background with perspective (JPEG)."""
    import cv2

    rng = random.Random(seed)
    page = _page_images(render_native(spec), 150)[0].convert("RGB")
    w, h = page.size
    canvas_w, canvas_h = int(w * 1.4), int(h * 1.3)
    src = np.array([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float32)
    j = lambda a: rng.uniform(-a, a)  # noqa: E731
    ox, oy = canvas_w * 0.15, canvas_h * 0.1
    dst = np.array(
        [
            [ox + j(40), oy + j(40)],
            [ox + w + j(40), oy + j(60)],
            [ox + w + j(60), oy + h + j(40)],
            [ox + j(60), oy + h + j(40)],
        ],
        dtype=np.float32,
    )
    m = cv2.getPerspectiveTransform(src, dst)
    bg = (int(40 + j(10)), int(45 + j(10)), int(50 + j(10)))
    warped = cv2.warpPerspective(np.asarray(page), m, (canvas_w, canvas_h), borderValue=bg)
    buf = io.BytesIO()
    Image.fromarray(warped).save(buf, format="JPEG", quality=88)
    return buf.getvalue()


def render_docx(spec: DocSpec) -> bytes:
    """Minimal WordprocessingML (no python-docx dependency): headings, paragraphs,
    tables, page breaks between spec pages."""

    def run(text: str, bold: bool = False, size: int | None = None) -> str:
        rpr = ""
        if bold or size:
            rpr = (
                "<w:rPr>"
                + ("<w:b/>" if bold else "")
                + (f'<w:sz w:val="{size}"/>' if size else "")
                + "</w:rPr>"
            )
        return f'<w:r>{rpr}<w:t xml:space="preserve">{html.escape(text)}</w:t></w:r>'

    body: list[str] = []
    for i, p in enumerate(spec.pages):
        for b in p.blocks:
            if b.kind == "heading":
                body.append(f"<w:p>{run(b.text, bold=True, size=32)}</w:p>")
            elif b.table:
                rows = "".join(
                    "<w:tr>"
                    + "".join(f"<w:tc><w:p>{run(c, bold=r == 0)}</w:p></w:tc>" for c in row)
                    + "</w:tr>"
                    for r, row in enumerate(b.table.rows)
                )
                borders = "".join(
                    f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="000000"/>'
                    for s in ("top", "left", "bottom", "right", "insideH", "insideV")
                )
                body.append(
                    f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/><w:tblBorders>{borders}</w:tblBorders>'
                    f"</w:tblPr>{rows}</w:tbl><w:p/>"
                )
            else:
                body.append(f"<w:p>{run(b.text)}</w:p>")
        if i < len(spec.pages) - 1:
            body.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(body)}</w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/></Relationships>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", document)
    return buf.getvalue()


# ------------------------------------------------------- edge-case fixtures


def encrypted_pdf(user_password: str | None = "secret") -> bytes:
    src = render_native(invoice(1))
    with pymupdf.open(stream=src, filetype="pdf") as doc:
        data: bytes = doc.tobytes(
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            user_pw=user_password or "",
            owner_pw="owner-" + (user_password or "x"),
            permissions=pymupdf.PDF_PERM_PRINT if user_password is None else -1,
        )
    return data


def truncated_pdf() -> bytes:
    data = render_native(invoice(2))
    return data[: len(data) // 2]


def broken_xref_pdf() -> bytes:
    """Valid content with a corrupted xref offset table (repairable)."""
    data = bytearray(render_native(invoice(3)))
    idx = data.rfind(b"startxref")
    if idx > 0:
        data[idx + 10 : idx + 16] = b"999999"
    return bytes(data)


def zero_page_pdf() -> bytes:
    return (
        b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Kids [] /Count 0 >>\nendobj\n"
        b"trailer\n<< /Root 1 0 R /Size 3 >>\n%%EOF\n"
    )


def with_blank_page(pdf: bytes) -> bytes:
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        doc.new_page(width=A4[0], height=A4[1])
        data: bytes = doc.tobytes()
    return data


def garbage_text_layer_pdf(seed: int = 7) -> bytes:
    """A scan with a junk invisible text layer (bad prior OCR)."""
    scanned = render_scanned(invoice(seed), seed)
    with pymupdf.open(stream=scanned, filetype="pdf") as doc:
        for page in doc:
            page.insert_text((60, 100), "x7#q zz9 ;;kq 0o0o lll1 %%r " * 6, fontsize=9, render_mode=3)
        data: bytes = doc.tobytes()
    return data


def outlined_text_pdf(spec: DocSpec, dpi: int = 200) -> bytes:
    """Text converted to vector outlines (no text layer, no images), as design
    tools export it: the rendered page is traced into filled contour paths."""
    import cv2

    out = pymupdf.open()
    for img in _page_images(render_native(spec), dpi):
        a = np.asarray(img.convert("L"))
        _, bw = cv2.threshold(a, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        contours, hier = cv2.findContours(bw, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
        s = 72 / dpi
        page = out.new_page(width=img.width * s, height=img.height * s)
        shape = page.new_shape()
        for i, c in enumerate(contours):
            if len(c) < 3:
                continue
            pts = [pymupdf.Point(float(x) * s, float(y) * s) for x, y in c[:, 0, :]]
            shape.draw_polyline([*pts, pts[0]])
            hole = hier is not None and hier[0][i][3] != -1  # inner contour (counter of "o", "a")
            shape.finish(fill=(1, 1, 1) if hole else (0, 0, 0), color=None, closePath=True)
        shape.commit()
    data: bytes = out.tobytes()
    out.close()
    return data


def tiff_multipage(spec: DocSpec, dpi: int = 200) -> bytes:
    imgs = _page_images(render_native(spec), dpi)
    buf = io.BytesIO()
    imgs[0].save(
        buf, format="TIFF", save_all=True, append_images=imgs[1:], dpi=(dpi, dpi), compression="tiff_lzw"
    )
    return buf.getvalue()
