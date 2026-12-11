"""Synthetic document content + ground truth (spec §5.2). Rendering lives in render.py.

Everything is drawn from one `random.Random(seed)` (Faker seeded from it), so a (layout, seed)
pair always yields the same document and the same ground truth.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from faker import Faker

CENT = Decimal("0.01")


def q2(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Style:
    locale: str
    lang: str
    currency: str
    symbol: str
    symbol_before: bool
    thousands: str
    decimal: str
    date_fmt: str  # strftime pattern or "long" / "long_dmy" / "short_mon"
    tax_label: str
    tax_rates: tuple[str, ...]
    show_code: bool = False  # "EUR 1.234,56" instead of the symbol
    tax_id_label: str = "VAT No."

    def money(self, x: Decimal) -> str:
        neg = x < 0
        s = f"{abs(x):,.2f}".replace(",", "\x00").replace(".", self.decimal).replace("\x00", self.thousands)
        if self.show_code:
            s = f"{self.currency} {s}"
        elif self.symbol_before:
            s = f"{self.symbol}{s}" if len(self.symbol) == 1 else f"{self.symbol} {s}"
        else:
            s = f"{s} {self.symbol}"
        return f"-{s}" if neg else s

    def number(self, x: Decimal) -> str:
        if x == x.to_integral_value():
            return f"{int(x):,}".replace(",", self.thousands)
        return f"{x:,.2f}".replace(",", "\x00").replace(".", self.decimal).replace("\x00", self.thousands)

    def date(self, d: date) -> str:
        months = MONTHS.get(self.lang, MONTHS["en"])
        if self.date_fmt == "long":
            return f"{months[d.month - 1]} {d.day}, {d.year}"
        if self.date_fmt == "long_dmy":
            return f"{d.day} {months[d.month - 1]} {d.year}"
        if self.date_fmt == "short_mon":
            return f"{d.day:02d} {months[d.month - 1][:3]} {d.year}"
        return d.strftime(self.date_fmt)


MONTHS = {
    "en": [
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ],
    "de": [
        "Januar",
        "Februar",
        "März",
        "April",
        "Mai",
        "Juni",
        "Juli",
        "August",
        "September",
        "Oktober",
        "November",
        "Dezember",
    ],
    "fr": [
        "janvier",
        "février",
        "mars",
        "avril",
        "mai",
        "juin",
        "juillet",
        "août",
        "septembre",
        "octobre",
        "novembre",
        "décembre",
    ],
    "nl": [
        "januari",
        "februari",
        "maart",
        "april",
        "mei",
        "juni",
        "juli",
        "augustus",
        "september",
        "oktober",
        "november",
        "december",
    ],
    "es": [
        "enero",
        "febrero",
        "marzo",
        "abril",
        "mayo",
        "junio",
        "julio",
        "agosto",
        "septiembre",
        "octubre",
        "noviembre",
        "diciembre",
    ],
}

STYLES: tuple[Style, ...] = (
    Style(
        "en_US",
        "en",
        "USD",
        "$",
        True,
        ",",
        ".",
        "%m/%d/%Y",
        "Sales tax",
        ("0", "6.25", "7", "8.875"),
        tax_id_label="EIN",
    ),
    Style("en_US", "en", "USD", "$", True, ",", ".", "long", "Tax", ("0", "8.25"), tax_id_label="Tax ID"),
    Style("en_GB", "en", "GBP", "£", True, ",", ".", "%d/%m/%Y", "VAT", ("20",)),
    Style("en_GB", "en", "GBP", "£", True, ",", ".", "long_dmy", "VAT", ("20", "5")),
    Style("en_IE", "en", "EUR", "€", True, ",", ".", "short_mon", "VAT", ("23", "13.5")),
    Style(
        "de_DE", "de", "EUR", "€", False, ".", ",", "%d.%m.%Y", "MwSt.", ("19", "7"), tax_id_label="USt-IdNr."
    ),
    Style(
        "de_DE",
        "de",
        "EUR",
        "€",
        False,
        ".",
        ",",
        "%d.%m.%Y",
        "USt.",
        ("19",),
        show_code=True,
        tax_id_label="USt-IdNr.",
    ),
    Style(
        "fr_FR",
        "fr",
        "EUR",
        "€",
        False,
        "\u202f",
        ",",
        "%d/%m/%Y",
        "TVA",
        ("20", "5.5"),
        tax_id_label="N° TVA",
    ),
    Style("nl_NL", "nl", "EUR", "€", True, ".", ",", "%d-%m-%Y", "BTW", ("21", "9"), tax_id_label="BTW-nr."),
    Style("es_ES", "es", "EUR", "€", False, ".", ",", "%d/%m/%Y", "IVA", ("21", "10"), tax_id_label="NIF"),
    Style(
        "en_CA",
        "en",
        "CAD",
        "CA$",
        True,
        ",",
        ".",
        "%Y-%m-%d",
        "GST/HST",
        ("5", "13"),
        tax_id_label="GST No.",
    ),
    Style("en_AU", "en", "AUD", "A$", True, ",", ".", "%d/%m/%Y", "GST", ("10",), tax_id_label="ABN"),
    Style("en_US", "en", "USD", "$", True, ",", ".", "%Y-%m-%d", "Tax", ("0",), show_code=True),
)

LABELS: dict[str, dict[str, str]] = {
    "en": {
        "invoice": "Invoice",
        "credit_note": "Credit Note",
        "po": "Purchase Order",
        "number": "Invoice No.",
        "date": "Invoice Date",
        "due": "Due Date",
        "bill_to": "Bill To",
        "ship_to": "Ship To",
        "description": "Description",
        "qty": "Qty",
        "unit": "Unit Price",
        "amount": "Amount",
        "subtotal": "Subtotal",
        "total": "Total",
        "due_amount": "Amount Due",
        "paid": "Amount Paid",
        "terms": "Payment Terms",
        "po_number": "PO Number",
        "page": "Page",
        "supplier": "Supplier",
        "buyer": "Buyer",
        "delivery": "Delivery Date",
        "thanks": "Thank you for your business.",
    },
    "de": {
        "invoice": "Rechnung",
        "credit_note": "Gutschrift",
        "po": "Bestellung",
        "number": "Rechnungsnr.",
        "date": "Rechnungsdatum",
        "due": "Fällig am",
        "bill_to": "Rechnungsempfänger",
        "ship_to": "Lieferadresse",
        "description": "Bezeichnung",
        "qty": "Menge",
        "unit": "Einzelpreis",
        "amount": "Betrag",
        "subtotal": "Zwischensumme",
        "total": "Gesamtbetrag",
        "due_amount": "Zu zahlen",
        "paid": "Bezahlt",
        "terms": "Zahlungsbedingungen",
        "po_number": "Bestellnr.",
        "page": "Seite",
        "supplier": "Lieferant",
        "buyer": "Besteller",
        "delivery": "Liefertermin",
        "thanks": "Vielen Dank für Ihren Auftrag.",
    },
    "fr": {
        "invoice": "Facture",
        "credit_note": "Avoir",
        "po": "Bon de commande",
        "number": "N° de facture",
        "date": "Date de facture",
        "due": "Échéance",
        "bill_to": "Facturer à",
        "ship_to": "Livrer à",
        "description": "Désignation",
        "qty": "Qté",
        "unit": "Prix unitaire",
        "amount": "Montant",
        "subtotal": "Total HT",
        "total": "Total TTC",
        "due_amount": "Net à payer",
        "paid": "Acompte versé",
        "terms": "Conditions de paiement",
        "po_number": "N° de commande",
        "page": "Page",
        "supplier": "Fournisseur",
        "buyer": "Acheteur",
        "delivery": "Date de livraison",
        "thanks": "Merci de votre confiance.",
    },
    "nl": {
        "invoice": "Factuur",
        "credit_note": "Creditnota",
        "po": "Inkooporder",
        "number": "Factuurnummer",
        "date": "Factuurdatum",
        "due": "Vervaldatum",
        "bill_to": "Factuuradres",
        "ship_to": "Afleveradres",
        "description": "Omschrijving",
        "qty": "Aantal",
        "unit": "Prijs",
        "amount": "Bedrag",
        "subtotal": "Subtotaal",
        "total": "Totaal",
        "due_amount": "Te betalen",
        "paid": "Betaald",
        "terms": "Betalingstermijn",
        "po_number": "Ordernummer",
        "page": "Pagina",
        "supplier": "Leverancier",
        "buyer": "Koper",
        "delivery": "Leverdatum",
        "thanks": "Bedankt voor uw opdracht.",
    },
    "es": {
        "invoice": "Factura",
        "credit_note": "Factura rectificativa",
        "po": "Orden de compra",
        "number": "N.º de factura",
        "date": "Fecha",
        "due": "Vencimiento",
        "bill_to": "Facturar a",
        "ship_to": "Enviar a",
        "description": "Concepto",
        "qty": "Cant.",
        "unit": "Precio",
        "amount": "Importe",
        "subtotal": "Base imponible",
        "total": "Total",
        "due_amount": "Total a pagar",
        "paid": "Pagado",
        "terms": "Forma de pago",
        "po_number": "N.º de pedido",
        "page": "Página",
        "supplier": "Proveedor",
        "buyer": "Comprador",
        "delivery": "Fecha de entrega",
        "thanks": "Gracias por su confianza.",
    },
}

CATALOG: tuple[tuple[str, tuple[int, int], tuple[int, int]], ...] = (
    # (description template, unit price range in whole currency units, quantity range)
    ("Consulting services — {w}", (80, 250), (1, 40)),
    ("Software license: {W} Pro (annual)", (120, 2400), (1, 25)),
    ("Office chair, ergonomic, model {code}", (90, 650), (1, 12)),
    ("A4 copy paper, 80 g/m², box of 5 reams", (18, 45), (1, 30)),
    ("Freight & handling", (15, 400), (1, 1)),
    ("On-site support (hours)", (60, 180), (1, 24)),
    ("Laptop docking station {code}", (110, 320), (1, 10)),
    ("Cloud hosting — {w} tier, monthly", (25, 900), (1, 12)),
    ("Printed brochures, {n} pcs", (150, 1800), (1, 3)),
    ("Maintenance contract {W}", (300, 5000), (1, 1)),
    ("Toner cartridge {code}", (35, 140), (1, 16)),
    ("Translation services ({n} words)", (60, 1200), (1, 4)),
    ("Catering for {n} attendees", (200, 3000), (1, 1)),
    ("Industrial fasteners, pack of {n}", (4, 60), (5, 200)),
    ("Training workshop: {W}", (400, 4500), (1, 3)),
    ("Hard drive 4TB, {code}", (70, 190), (1, 20)),
    ("Design and layout work", (45, 140), (2, 60)),
    ("Annual subscription — {W} journal", (40, 600), (1, 5)),
)

SERVICES = (
    "Office visit",
    "X-ray",
    "Laboratory panel",
    "Physical therapy session",
    "Prescription",
    "Emergency room fee",
    "Towing",
    "Windshield replacement",
    "Body repair labour",
    "Rental car (daily)",
    "Dental cleaning",
    "Filling, composite",
    "Crown, porcelain",
    "Root canal",
    "Orthodontic consult",
)
INSURERS = (
    "Northwind Mutual",
    "Harbor Point Insurance",
    "Crescent Assurance",
    "Bluegate Health",
    "Summit Shield",
    "Lakeside Casualty",
)


@dataclass
class Line:
    description: str
    quantity: Decimal
    unit_price: Decimal
    tax_rate: Decimal

    @property
    def amount(self) -> Decimal:
        return q2(self.quantity * self.unit_price)


@dataclass
class Party:
    name: str
    address_lines: list[str]
    tax_id: str | None = None
    email: str | None = None
    phone: str | None = None

    @property
    def address(self) -> str:
        return ", ".join(self.address_lines)


@dataclass
class SynthDoc:
    kind: str  # invoice | credit_note | purchase_order | claim_form
    style: Style
    labels: dict[str, str]
    number: str
    issue_date: date
    vendor: Party
    customer: Party
    lines: list[Line]
    due_date: date | None = None
    po_number: str | None = None
    payment_terms: str | None = None
    ship_to: Party | None = None
    amount_paid: Decimal = Decimal(0)
    notes: str | None = None
    bank: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    # --- derived amounts --------------------------------------------------------
    @property
    def subtotal(self) -> Decimal:
        return sum((ln.amount for ln in self.lines), Decimal(0))

    def tax_breakdown(self) -> list[tuple[Decimal, Decimal, Decimal]]:
        """(rate, base, tax) per rate, tax rounded per rate group."""
        groups: dict[Decimal, Decimal] = {}
        for ln in self.lines:
            groups[ln.tax_rate] = groups.get(ln.tax_rate, Decimal(0)) + ln.amount
        return [(r, b, q2(b * r / 100)) for r, b in sorted(groups.items()) if r > 0]

    @property
    def tax_total(self) -> Decimal:
        return sum((t for _, _, t in self.tax_breakdown()), Decimal(0))

    @property
    def total(self) -> Decimal:
        return self.subtotal + self.tax_total

    @property
    def amount_due(self) -> Decimal:
        return self.total - self.amount_paid

    @property
    def has_tax(self) -> bool:
        return self.tax_total != 0

    @property
    def mixed_rates(self) -> bool:
        return len({ln.tax_rate for ln in self.lines}) > 1


def _party(fk: Faker, rng: random.Random, company: bool, style: Style) -> Party:
    name = fk.company() if company else fk.name()
    addr = [ln.strip() for ln in fk.address().replace("\r", "").split("\n") if ln.strip()]
    tax_id = None
    if company and rng.random() < 0.8:
        prefix = style.locale.split("_")[1]
        tax_id = (
            f"{prefix}{rng.randrange(10**8, 10**9)}"
            if style.lang != "en" or prefix in {"GB", "IE"}
            else f"{rng.randrange(10, 99)}-{rng.randrange(10**6, 10**7)}"
        )
    return Party(
        name,
        addr,
        tax_id,
        fk.company_email() if rng.random() < 0.7 else None,
        fk.phone_number() if rng.random() < 0.6 else None,
    )


def _lines(fk: Faker, rng: random.Random, style: Style, n: int, mixed: bool) -> list[Line]:
    rates = [Decimal(r) for r in style.tax_rates]
    main_rate = rates[0]
    out = []
    for _ in range(n):
        tmpl, (plo, phi), (qlo, qhi) = rng.choice(CATALOG)
        desc = tmpl.format(
            w=fk.word(),
            W=fk.word().capitalize(),
            code=f"{fk.lexify('??').upper()}-{rng.randrange(100, 9999)}",
            n=rng.choice([50, 100, 250, 500, 1000, 2500]),
        )
        price = q2(Decimal(rng.uniform(plo, phi)))
        if rng.random() < 0.4:
            price = price.to_integral_value() + Decimal(rng.choice(["0", "0.50", "0.99", "0.95"]))
        qty = Decimal(rng.randint(qlo, qhi))
        if rng.random() < 0.08:
            qty = Decimal(rng.choice(["0.5", "1.5", "2.25", "7.5"]))
        rate = rng.choice(rates) if mixed and len(rates) > 1 else main_rate
        out.append(Line(desc, qty, price, rate))
    return out


def make_invoice(rng: random.Random, *, purchase_order: bool = False) -> SynthDoc:
    style = rng.choice(STYLES)
    fk = Faker(style.locale)
    fk.seed_instance(rng.randrange(2**31))
    labels = LABELS[style.lang]
    credit = not purchase_order and rng.random() < 0.1
    n_lines = rng.choice([1, 2, 3, 4, 5, 6, 8, 10, 12]) if rng.random() < 0.85 else rng.randint(25, 60)
    mixed = len(style.tax_rates) > 1 and rng.random() < 0.35
    lines = _lines(fk, rng, style, n_lines, mixed)
    if not mixed and rng.random() < 0.08:
        for ln in lines:
            ln.tax_rate = Decimal(0)
    if credit:
        for ln in lines:
            ln.unit_price = -ln.unit_price
    issue = date(2024, 1, 1) + timedelta(days=rng.randrange(0, 1060))
    kind = "purchase_order" if purchase_order else ("credit_note" if credit else "invoice")
    prefix = rng.choice(["INV-", "", "RE", "F", "CN-" if credit else "IN", "#"])
    number = f"{prefix}{issue.year if rng.random() < 0.5 else ''}{rng.randrange(1000, 999999)}"
    if purchase_order:
        number = f"{rng.choice(['PO-', 'PO', 'BO-', ''])}{rng.randrange(10000, 9999999)}"
    doc = SynthDoc(
        kind=kind,
        style=style,
        labels=labels,
        number=number,
        issue_date=issue,
        vendor=_party(fk, rng, True, style),
        customer=_party(fk, rng, rng.random() < 0.85, style),
        lines=lines,
    )
    if rng.random() < 0.75:
        days = rng.choice([7, 14, 30, 30, 45, 60])
        doc.due_date = issue + timedelta(days=days)
        if rng.random() < 0.7:
            doc.payment_terms = rng.choice([f"Net {days}", f"{days} days", f"Payable within {days} days"])
    if not purchase_order and rng.random() < 0.3:
        doc.po_number = f"PO-{rng.randrange(10000, 999999)}"
    if rng.random() < 0.3:
        doc.ship_to = _party(fk, rng, False, style)
    if not purchase_order and not credit and rng.random() < 0.1:
        doc.amount_paid = q2(doc.total * Decimal(rng.choice(["0.25", "0.5", "0.3"])))
    if rng.random() < 0.5:
        doc.bank = f"IBAN {fk.iban()}" if style.currency != "USD" else f"ABA {fk.aba()} · Acct {fk.bban()}"
    if rng.random() < 0.3:
        doc.notes = fk.sentence(nb_words=12)
    if purchase_order:
        doc.extra["delivery_date"] = (issue + timedelta(days=rng.randint(5, 40))).isoformat()
    return doc


def make_claim(rng: random.Random) -> SynthDoc:
    style = rng.choice([s for s in STYLES if s.lang == "en"])
    fk = Faker(style.locale)
    fk.seed_instance(rng.randrange(2**31))
    incident = date(2024, 1, 1) + timedelta(days=rng.randrange(0, 1000))
    lines = [
        Line(rng.choice(SERVICES), Decimal(rng.randint(1, 3)), q2(Decimal(rng.uniform(40, 2400))), Decimal(0))
        for _ in range(rng.randint(1, 7))
    ]
    insurer = Party(rng.choice(INSURERS), [ln for ln in fk.address().split("\n") if ln])
    doc = SynthDoc(
        kind="claim_form",
        style=style,
        labels=LABELS["en"],
        number=f"CLM-{rng.randrange(10**6, 10**8)}",
        issue_date=incident + timedelta(days=rng.randint(1, 30)),
        vendor=insurer,
        customer=_party(fk, rng, False, style),
        lines=lines,
    )
    doc.extra.update(
        policy_number=f"{fk.lexify('???').upper()}{rng.randrange(10**6, 10**7)}",
        incident_date=incident.isoformat(),
        incident_description=fk.sentence(nb_words=14),
    )
    return doc


def ground_truth(
    doc: SynthDoc, cols: tuple[str, ...] = ("description", "qty", "unit", "amount")
) -> tuple[str, dict[str, Any]]:
    """(doc_type, ground_truth) matching schemas/eval/eval_case.v1.json.

    `cols` are the line-item columns the layout renders: only visible values are ground truth.
    """
    cur = doc.style.currency

    def m(x: Decimal) -> dict[str, Any]:
        return {"amount": str(q2(x)), "currency": cur}

    show_rate = "rate" in cols and doc.mixed_rates  # the template hides a single-rate column
    lines = []
    for ln in doc.lines:
        li: dict[str, Any] = {"description": ln.description, "amount": m(ln.amount)}
        if "qty" in cols:
            li["quantity"] = str(ln.quantity)
        if "unit" in cols:
            li["unit_price"] = m(ln.unit_price)
        if show_rate:
            li["tax_rate"] = str(ln.tax_rate)
        lines.append(li)
    if doc.kind == "claim_form":
        gt: dict[str, Any] = {
            "claim_number": doc.number,
            "policy_number": doc.extra["policy_number"],
            "claimant_name": doc.customer.name,
            "insurer_name": doc.vendor.name,
            "incident_date": doc.extra["incident_date"],
            "submitted_date": doc.issue_date.isoformat(),
            "claim_amount": m(doc.subtotal),
            "line_items": [
                {k: v for k, v in li.items() if k in {"description", "quantity", "amount"}} for li in lines
            ],
        }
        return "claim_form", gt
    gt = {
        "document_subtype": doc.kind,
        "vendor_name": doc.vendor.name,
        "vendor_address": doc.vendor.address,
        "customer_name": doc.customer.name,
        "customer_address": doc.customer.address,
        "invoice_date": doc.issue_date.isoformat(),
        "currency": cur,
        "subtotal": m(doc.subtotal),
        "total_amount": m(doc.total),
        "line_items": lines,
    }
    if doc.kind == "purchase_order":
        gt["po_number"] = doc.number
        gt["extra"] = {"delivery_date": doc.extra["delivery_date"]}
    else:
        gt["invoice_number"] = doc.number
        if doc.po_number:
            gt["po_number"] = doc.po_number
    if doc.has_tax:
        gt["tax_total"] = m(doc.tax_total)
    if doc.vendor.tax_id:
        gt["vendor_tax_id"] = doc.vendor.tax_id
    if doc.due_date:
        gt["due_date"] = doc.due_date.isoformat()
    if doc.payment_terms:
        gt["payment_terms"] = doc.payment_terms
    if doc.amount_paid:
        gt["amount_due"] = m(doc.amount_due)
    return ("purchase_order" if doc.kind == "purchase_order" else "invoice"), gt
