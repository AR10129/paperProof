"""Extraction without a model: labels, positions and patterns (ADR-0021, ADR-0022).

Deliberately simple and general: no per-vendor templates. It runs in milliseconds, costs
nothing and gives every later extractor a number to beat.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection
from dataclasses import replace
from decimal import Decimal
from itertools import pairwise
from typing import Any

from paperproof_worker.extract.contracts import extract_contract
from paperproof_worker.extract.layout import Line, Segment, below, build_lines
from paperproof_worker.extract.types import SCHEMAS, Candidate, Evidence, Extraction, field_names
from paperproof_worker.normalize import parse_amount, parse_currency, parse_date

# v2: M4 baseline, v3: M5, v4: M6 as scored on test, v5: amendment title fix, v6: clauses.v2
VERSION = "rules.v9"

_NO = r"(?:no|nr|num|number|#|id|ref)\b\.?|#"
_ADVERTISER = r"advertiser(?: name)?"
LABELS: dict[str, dict[str, tuple[str, ...]]] = {
    "invoice": {
        "invoice_number": (
            rf"(?:tax )?(?:invoice|credit note|credit memo|bill)\s*(?:{_NO})",
            r"rechnungs-?\s?(?:nr|nummer)\.?",
            r"(?:facture|factura|factuur)\s?(?:n[°ºo]\.?|nummer|nr\.?)|n[\Wºo]{0,3}de\s?(?:facture|factura)",
            r"inv\.?\s*(?:no|#)\.?",
            rf"(?:order|document)\s*(?:{_NO})",  # last: an invoice prints the number of its order too
        ),
        "po_number": (
            rf"(?:p\.?\s?o\.?|purchase order)\s*(?:{_NO})",
            r"purchase order(?=\W{1,4}[A-Z]{0,4}-?\d)",
            r"your (?:order|ref(?:erence)?)\b|bestell-?\s?(?:nr|nummer)\.?",
            r"(?:n[\Wºo]{0,3}de\s?)?(?:pedido|commande)|orden de compra|bon de commande|bestellung(?=\W{1,4}[A-Z]{0,4}-?\d)",
        ),
        "invoice_date": (
            r"(?:invoice|issue|order|document|bill|credit note) date",
            r"date of issue|date issued|issued(?: on)?",
            r"rechnungsdatum|date de facture|fecha(?: de factura)?(?! de)|factuurdatum|datum",
            r"date",
        ),
        "due_date": (
            r"(?:payment )?due(?: date| by| on)|pay(?:ment)? by",
            r"f[aä]llig(?:keit)?(?:sdatum| am)?|[eé]ch[eé]ance|vencimiento|vervaldatum",
        ),
        "vendor_tax_id": (
            r"(?:n[°ºo]\.?\s*)?(?:vat|gst|tax|abn|ein|ust|tva|btw|nif|cif)[\s-]*(?:reg(?:istration)?\.?)?\s*(?:no|nr|number|id|idnr)?\.?(?: no\.?)?",
        ),
        "customer_name": (
            r"bill(?:ed)?\s?to|sold\s?to|invoice\s?to|customer(?: name)?|client",
            r"agency(?: name)?(?=\W*(?:$|:))",  # billed for the advertiser; not "Agency Code", "Agency Commission"
            _ADVERTISER,  # billed itself if there is no agency
            r"buyer(?=\W*$)",  # after these: broadcast invoices name an agency's buyer too
            r"rechnung an|rechnungsempf\w*|factur[eé]r? [aà]|facturar a|destinataire|cliente|klant|besteller|comprador|acheteur",
        ),
        "advertiser_name": (_ADVERTISER,),
        "subtotal": (
            r"sub\s?-?total|net (?:total|amount)(?! due)|total (?:net|excl\w*|ht)|zwischensumme|netto|base imponible",
        ),
        "tax_total": (
            r"(?:total )?(?:sales tax|vat|gst|hst|tax(?:es)?|mwst|ust|tva|iva|btw)(?!\W*(?:no|nr|id|idnr|reg\w*|number|invoice)(?![a-z]))(?: (?:total|amount))?(?:\s*\(?@?\s*[\d.,]+\s?%\)?)?",
        ),
        "total_amount": (
            r"gross (?:amount|total|billing|order)(?: amount)?|(?:order|contract|invoice) gross",
            r"grand total|total (?:amount|incl\w*|ttc|gross|invoice)|(?:invoice|order|contract) total|gesamt(?:betrag|summe)",
            r"totals?",
        ),
        "amount_due": (
            r"net amount due",
            r"(?:amount|balance|total) (?:due|payable)|balance|zahlbetrag|zu zahlen|[àa] payer|te betalen|net due",
        ),
        "payment_terms": (
            r"(?:payment\W{1,2})?terms(?: of payment)?|zahlungsbedingungen|conditions de paiement|(?:forma|condiciones) de pago",
        ),
        "currency": (r"currency|w[aä]hrung|devise",),
    },
    "receipt": {
        "date": (r"(?:invoice |receipt |bill )?date(?:\s*/?\s*time)?|tgl|tanggal",),
        "subtotal": (r"sub\s?-?\s?t(?:ota|t)l(?: \(?(?:excl|before)[^\d]*)?",),
        "tax_total": (
            r"(?:total )?(?:tax|gst|pb1|ppn|vat|pajak|p\.?b\.?1)(?: (?:amount|payable|total))?(?:\s*\(?@?\s*[\d.,]+\s?%\)?)?",
        ),
        "total_amount": (
            r"(?:grand|final|rounded|nett?) total(?: \(rm\))?|total (?:am(?:oun)?t )?(?:payable|due|rounded)|am(?:oun)?t due",
            r"nett?o?(?: am(?:oun)?t)?",
            r"(?:take\s?(?:out|away)|eat[\s-]?in|dine[\s-]?in) total|total (?:sales |am(?:oun)?t )?\(?incl(?!udes)[^\d]*",
            r"total (?:am(?:oun)?t|rm|\(rm\)|sales|bill|idr|rp)|ttl",
            r"(?:\d{1,2}\s)?total(?! (?:includes|qty|item|disc|saving))",
            r"tl|due|jumlah|tagihan",
        ),
    },
}
MONEY = frozenset({"subtotal", "tax_total", "total_amount", "amount_due"})
DATES = frozenset({"invoice_date", "due_date", "date"})
LAST_WINS = frozenset({"total_amount", "amount_due", "subtotal"})  # running totals end with the real one
_MONEY_TEXT = re.compile(
    r"\(?[-−]?\s?(?:[A-Z]{3}\s?|[$€£@]|RM\s?|Rp\.?\s?)?\d[\d.,' ]*\d(?:\s?(?:[€$£]|[A-Z]{3}\b))?\)?|\b\d\b"
)
_COMPANY = re.compile(
    r"\b(inc|llc|ltd|limited|gmbh|corp(?:oration)?|company|co|plc|lp|llp|ag|kg|s\.?a\.?|b\.?v\.?|"
    r"sdn\.? bhd|pty|s\.?l\.?|sarl|enterprise|trading|restaurant|bank|group|services)\b\.?",
    re.I,
)
_NOT_NAME = re.compile(
    r"^\W*(tax )?(invoice|receipt|bill|credit note|purchase order|order|page|date|contract|statement|"
    r"original|duplicate|copy|cash|facture|rechnung|factura|factuur|www|tel|phone|fax)\b"
    r"|^\W*(received|paid|property)\W*$"  # a stamp or a label, unless more follows
    r"|^.*(?:\bwww\.|https?:)",
    re.I,
)


_LABEL_WORDS = re.compile(r"\b(date|number|code|ref|revision|no|id|ship to|\w+datum|\w+nr)\b", re.I)


def _evidence(seg: Segment) -> tuple[Evidence, ...]:
    return tuple(Evidence(b, t) for b, t in seg.parts or ((seg.block_id, seg.text),))


def _candidate(value: str, seg: Segment) -> Candidate:
    return Candidate(value, "found", _evidence(seg))


# Punctuation between a label and its value. "Total: -12.00": a minus that follows a space or colon
# and touches the number belongs to the value; "Total - 12.00" and "Total-12.00" are separators.
_SEPARATOR = re.compile(r"(?:[ :.#–\t]|-(?!(?<=[ :\t]-)(?:(?:[$€£]|RM|Rp\.?|[A-Z]{3})\s?)?\d))+")


def _label_rest(seg: Segment, pattern: str, money: bool = False) -> str | None:
    """What follows the label if the segment starts with it, else None."""
    start = rf"\W{{0,3}}(?:{pattern})"
    # "Payment TermsNet 14": the gap was lost, but the capital shows where the value starts.
    m = re.match(rf"{start}(?![a-z])", seg.text, re.I) or re.match(
        rf"{start}(?-i:(?<=[a-z])(?=[A-Z0-9]))", seg.text, re.I
    )
    if not m:
        return None
    if money:
        sep = _SEPARATOR.match(seg.text, m.end())
        return seg.text[sep.end() if sep else m.end() :]
    return seg.text[m.end() :].lstrip(" :.#-–\t")


def _money_in(text: str) -> str | None:
    """The last amount in the text. A bare small integer ("Total spots 47") is a count, not money."""
    hits = [m.group(0).strip() for m in _MONEY_TEXT.finditer(re.sub(r"\(?@?\s*[\d.,]+\s?%\)?", " ", text))]
    hits = [h for h in hits if parse_amount(h) is not None and re.search(r"[^\d\s]|\d{4}", h)]
    return hits[-1] if hits else None


def _ident(text: str) -> str | None:
    m = re.match(r"[A-Za-z0-9][\w./\-]*", text.lstrip("# "))
    return m.group(0).rstrip(".-/") if m and re.search(r"\d", m.group(0)) else None


def _date_in(text: str) -> str | None:
    return text if parse_date(text)[0] else None


def _tax_id(text: str) -> str | None:
    m = re.match(r"[A-Z]{0,4}[\s\-]?\d[\dA-Z .\-]{5,}?(?=\s+[A-Za-z]+\b(?!\s*\d)|[^\dA-Z .\-]|$)", text)
    return m.group(0).strip() if m else None


def _advertiser(text: str) -> str | None:
    """ "Advertiser | Product | Estimate Number" can head a table: the name is then below, not beside."""
    text = re.sub(r"\s+Invoice(?: D\w*)?$", "", text)  # the next label, run into the name on a scan
    return None if re.fullmatch(r"\W*(?:product|estimate|order brand)\W*", text, re.I) else _plain(text)


def _plain(text: str) -> str | None:
    """Text that is a value, not another label ("Name:", "Original Date / Revision")."""
    text = text.strip()
    if text.endswith(":") or (not re.search(r"\d", text) and _LABEL_WORDS.search(text)):
        return None
    return text if re.search(r"[A-Za-z]{2}", text) else None


def _reader(name: str) -> Callable[[str], str | None]:
    if name in MONEY:
        return _money_in
    if name in DATES:
        return _date_in
    if name in ("invoice_number", "po_number"):
        return _ident
    if name == "vendor_tax_id":
        return _tax_id
    return _advertiser if name == "advertiser_name" else _plain


_BLOCK_LABEL = r"\W*(?:bill(?:ed)?\s?to|sold\s?to|invoice\s?to|buyer|rechnung an|rechnungsempf\w*|factur[eé]r? [aà]|facturar a|destinataire|besteller|comprador|acheteur)\b"


def _places(lines: list[Line], i: int, j: int, name: str, pattern: str) -> list[tuple[str, Segment]]:
    """Where the value of a label can be: after it in the segment, to its right, or below it."""
    ln, seg = lines[i], lines[i].segments[j]
    right = ln.segments[j + 1 :]
    rest = _label_rest(seg, pattern, name in MONEY)
    if rest is None:
        # "Remit to: ...  Advertiser | Civic Nebraska": the label closes a longer segment.
        if (
            name in ("customer_name", "advertiser_name")
            and right
            and re.search(rf"\s(?:{pattern})\W*$", seg.text, re.I)
        ):
            return [(right[0].text, right[0])]
        return []
    out = [(rest, seg)] if rest else []
    if re.match(_BLOCK_LABEL, seg.text, re.I):  # heads a name-and-address block: read down first
        out += [(s.text, s) for s in below(lines, i, seg)]
    if name not in MONEY:
        out += [(s.text.lstrip(": "), s) for s in right[:2]]
    elif name == "total_amount":  # a totals row can show gross, commission and net: gross is largest
        out += sorted(
            ((s.text, s) for s in right), key=lambda t: parse_amount(_money_in(t[0])) or 0, reverse=True
        )
    else:
        out += [(s.text, s) for s in reversed(right)]
    if name in MONEY and not rest and not right:
        out += _level_with(lines, i, seg)
    if name not in MONEY or len(ln.segments) < 3:  # below a table header is a row, not the total
        out += [(s.text, s) for s in below(lines, i, seg)]
    return out


def _level_with(lines: list[Line], i: int, seg: Segment) -> list[tuple[str, Segment]]:
    """On a creased or tilted receipt the amount can sit half a line above or below its label."""
    out = []
    for ln in lines[max(0, i - 1) : i] + lines[i + 1 : i + 2]:
        s = ln.segments[0]
        shift = abs((s.y0 + s.y1) - (seg.y0 + seg.y1)) / 2
        alone = len(ln.segments) == 1 and not re.search(r"[A-Za-z]{3}", s.text)
        if ln.page == seg.page and alone and s.x0 > seg.x1 and shift <= 1.2 * seg.height:
            out.append((shift, s))
    return [(s.text, s) for _, s in sorted(out, key=lambda t: t[0])]


def find_labelled(lines: list[Line], name: str, patterns: tuple[str, ...]) -> Candidate | None:
    """Value of the first pattern that has one."""
    found = _find(lines, name, patterns, _reader(name))
    if found is None and name in MONEY:  # only if nothing in the document looks more like money
        found = _find_whole_money(lines, name, patterns)
    return found


def _find_whole_money(lines: list[Line], name: str, patterns: tuple[str, ...]) -> Candidate | None:
    """An amount printed as bare digits ("Total  500", "Total 45 000").

    It must be all that follows the label: "Total Spots 470" and a row of column totals are counts.
    Two digits are more likely a count than an amount.
    """
    for pattern in patterns:
        hits: list[Candidate] = []
        for ln in lines:
            for j, seg in enumerate(ln.segments):
                rest = _label_rest(seg, pattern, money=True)
                if rest is None:
                    continue
                after = [(rest, seg)] if rest.strip() else []
                after += [(s.text, s) for s in ln.segments[j + 1 :]]
                if len(after) == 1 and re.fullmatch(
                    r"-?(?:\d{3,7}|\d{1,3}(?: \d{3}){1,3})", after[0][0].strip()
                ):
                    hits.append(_candidate(after[0][0].strip(), after[0][1]))
        if hits:
            return hits[-1] if name in LAST_WINS else hits[0]
    return None


def _find(
    lines: list[Line], name: str, patterns: tuple[str, ...], read: Callable[[str], str | None]
) -> Candidate | None:
    for pattern in patterns:
        hits: list[Candidate] = []
        for i, ln in enumerate(lines):
            for j in range(len(ln.segments)):
                for text, where in _places(lines, i, j, name, pattern):
                    if (v := read(text)) is not None:
                        hits.append(_candidate(v, where))
                        break
        if hits:
            return hits[-1] if name in LAST_WINS else hits[0]
    return None


_SUPPLIER = r"\W*(?:supplier|vendor|seller|sold by|lieferant|fournisseur|proveedor|leverancier)(?: name)?\W*"
_REMIT = r"\W*remit(?:tance)?(?:\s(?:address|to))?\W*"
_BILLING = r"\W*billing address\W*"
_ATTENTION = re.compile(r"\W*att(?:entio)?n\b[:.]?\s*(?:accounts payable)?", re.I)
_PARTY_LINES = 10


def _party_column(lines: list[Line], heading: str) -> list[Segment]:
    """Everything printed under a heading such as BILL TO, which stands alone in its segment."""
    for i, ln in enumerate(lines):
        for s in ln.segments:
            if re.fullmatch(heading, s.text, re.I):
                return below(lines, i, s, max_lines=_PARTY_LINES, max_gap=2.5)
    return []


def _billing_block(lines: list[Line]) -> list[Segment]:
    """The name and address under "Billing Address:", which can be indented and set a few lines lower."""
    for i, ln in enumerate(lines):
        for s in ln.segments:
            if not re.fullmatch(_BILLING, s.text, re.I):
                continue
            h = max(1.0, s.height)
            for k, row in enumerate(lines[i + 1 : i + 8], i + 1):
                if row.page != s.page or row.y0 - s.y1 > 5 * h:
                    break
                first = row.segments[0]
                if s.x0 - h <= first.x0 <= s.x1 + 4 * h:
                    return [first, *below(lines, k, first, max_lines=_PARTY_LINES, max_gap=2.5)]
    return []


def _billed(block: list[Segment]) -> tuple[Candidate, Candidate | None] | None:
    """Name and address in that block, without the line for the attention of somebody."""
    if not block or not _plain(block[0].text):
        return None
    parts: list[Segment] = []
    for s in block[1:]:
        if m := _ATTENTION.match(s.text):
            rest = s.text[m.end() :].strip()  # a scan can join it with the street
            if not re.match(r"\d+\s", rest):
                continue
            s = replace(s, text=rest)
        if len(parts) == 4 or _AFTER_ADDRESS.search(s.text) or s.text.endswith(":"):
            break
        parts.append(s)
    return _candidate(block[0].text, block[0]), _address(parts)


def _first_page(lines: list[Line]) -> int:
    return lines[0].page if lines else 1


def _top_name(lines: list[Line], skip: Collection[Segment] = ()) -> tuple[int, Segment] | None:
    """The issuer is usually the first company-like or largest text at the top of page one.

    `skip` holds the customer's block: without it a customer called "... Ltd" beats a vendor
    whose name does not look like a company.
    """
    first = _first_page(lines)
    top = [(i, s) for i, ln in enumerate(lines[:12]) if ln.page == first for s in ln.segments[:1]]
    # Some letterheads are set at the right: look there too, but only at what reads like a company.
    top += [
        (i, s)
        for i, ln in enumerate(lines[:4])
        if ln.page == first
        for s in ln.segments[1:]
        if _COMPANY.search(s.text)
    ]
    top = [(i, s) for i, s in top if s not in skip]
    ok = [
        (i, s)
        for i, s in top
        if len(re.findall(r"[^\W\d]", s.text)) >= 4
        and not s.text.endswith(":")
        and "@" not in s.text
        and not _NOT_NAME.match(s.text)
    ][:6]
    if company := [t for t in ok if _COMPANY.search(t[1].text)]:
        return company[0]
    # A line with digits is more likely an address than a name.
    return max(ok, key=lambda t: (not re.search(r"\d", t[1].text), t[1].height)) if ok else None


_LEGAL_END = re.compile(r"\b(?:sdn\W{0,2}b[hn]d|ltd|limited|llc|inc|plc|gmbh|s/b)\b\W*$", re.I)
_REG_NO = re.compile(
    r"\s*\(?(?:co\.? (?:reg\.? )?no\.?\s*)?\b[A-Z]{0,3}\d[\w\-]{4,}(?:\s?[A-Z])?\)?\W*$", re.I
)


_FULL_NAME = re.compile(
    r"\W*(?!(?:co|company|enterprise|trading|hardware|stores?|holdings?|services?|restaurants?)\b)[^\W\d]{2,}",
    re.I,
)


def _receipt_header(lines: list[Line]) -> tuple[Candidate | None, Candidate | None]:
    """Shop name and address: the first lines of a receipt, in that order."""
    first = _first_page(lines)
    head: list[Segment] = []
    for ln in lines[:12]:
        s = ln.segments[0]
        if ln.page != first or (head and (_AFTER_ADDRESS.search(s.text) or _NOT_NAME.match(s.text))):
            break
        if head or (len(re.findall(r"[^\W\d]", s.text)) >= 4 and not _NOT_NAME.match(s.text)):
            head.append(s)
    if not head or _AFTER_ADDRESS.search(head[0].text):
        return None, None
    start, n = 0, 1
    for k in (2, 3):
        part = [_REG_NO.sub("", s.text) for s in head[:k]]
        if _LEGAL_END.search(part[0]):
            break
        if len(part) == k and _LEGAL_END.search(part[-1]) and not re.search(r"\d", " ".join(part[1:])):
            # "MYDIN / TRI SHAAS SDN BHD": a brand, then the company. "POPULAR BOOK / CO. (M) SDN BHD"
            # is one name on two lines: what precedes the suffix there is no name by itself.
            alone = re.sub(r"\([^)]*\)", " ", _LEGAL_END.sub("", part[-1]))
            wrapped = k == 3 or ")" in alone or not _FULL_NAME.match(alone)
            start, n = (0, k) if wrapped else (k - 1, k)
            break
    name = " ".join(_REG_NO.sub("", s.text) or s.text for s in head[start:n])
    name = re.sub(r"^.{0,12}\b(?:by|dimiliki(?: oleh)?)\s*:\s*", "", name, flags=re.I)
    rest = [
        s
        for s in head[n:]
        if not re.fullmatch(r"\W*(?:co\W+(?:reg\W+)?no\W+)?[\w\-]*\d[\w\-]*\W*", s.text, re.I)
    ]
    evidence = tuple(e for s in head[start:n] for e in _evidence(s))
    return Candidate(name, "found", evidence), _address(rest[:5])


def _before_tax_summary(lines: list[Line]) -> list[Line]:
    """The table of tax per rate at the end of a receipt has a "Total" row of its own."""
    for i, ln in enumerate(lines):
        if i and re.search(r"\b(?:gst|sst|tax|vat)\s?(?:summary|analysis)", ln.text, re.I):
            return lines[:i]
    return lines


def _total_after_rounding(lines: list[Line]) -> Candidate | None:
    """Cash totals are rounded to 5 cents: the total printed under "Rounding" is the one to pay."""
    for i in range(len(lines) - 1, 0, -1):
        if re.match(r"\W*(?:rounding|round adj)", lines[i].text, re.I):
            for ln in lines[i + 1 : i + 3]:
                if re.match(r"\W*(?:grand |final |nett? )?total\b(?!\W*(?:qty|item))", ln.text, re.I):
                    for s in reversed(ln.segments):
                        if v := _money_in(s.text):
                            return _candidate(v, s)
    return None


_AFTER_ADDRESS = re.compile(
    r"\b(?:main|billing)\s*:|\b(tel|phone|fax|e-?mail|vat|gst|tax|ust|tva|iva|btw|ein|abn|iban|aba|www|invoice|rechnung|facture|date|reg|receipt|cash|sales|mobile)\b|@|\+\d|^\W*(?:nif|cif|n[°ºo]\W{0,2}tva|ust\b|ust-id)|^\W*\(?\d{3,5}\)?[\d\-. x()]{6,}$",
    re.I,
)


def _address_below(lines: list[Line], i: int, seg: Segment, max_lines: int = 4) -> Candidate | None:
    parts: list[Segment] = []
    row = lines[i + 1].segments if i + 1 < len(lines) else ()
    aligned = any(abs(s.x0 - seg.x0) <= 0.5 * seg.height + 3 for s in row)
    if len(row) > 1 and row[0].x0 < seg.x0 and row[-1].x1 > seg.x1 and not aligned:
        # A centred letterhead: the address runs along the line under the name.
        for s in row:
            if _AFTER_ADDRESS.search(s.text):
                break
            parts.append(s)
        return _address(parts)
    heads = {s for ln in lines[i + 1 :] if _is_table_head(ln) for s in ln.segments}
    label = _left_of(lines[i], seg)
    if label and _PARTY_LABEL.match(label.text):  # "Advertiser  Acme / Product  Spring": rows of a form
        for ln in lines[i + 1 :]:
            other = _left_of(ln, seg)
            aligned = other is not None and abs(other.x0 - label.x0) <= seg.height
            if other and aligned and not re.search(r"address|street", other.text, re.I):
                heads |= set(ln.segments)
    for s in below(lines, i, seg, max_lines=max_lines + 1, max_gap=2.5):
        if s in heads:  # no address: the items start here
            break
        if not parts and re.fullmatch(r"\W*[\w\-]*\d[\w\-]*\W*", s.text):  # a registration number
            continue
        if len(parts) == max_lines or _AFTER_ADDRESS.search(s.text):
            break
        parts.append(s)
    return _address(parts)


_PARTY_LABEL = re.compile(r"\W*(?:agency|advertiser|customer|client|buyer|bill(?:ed)? to|sold to)\b", re.I)


def _left_of(ln: Line, value: Segment) -> Segment | None:
    """What is printed directly left of the column of `value` on this line."""
    return next((s for s in reversed(ln.segments) if s.x1 <= value.x0 + 1), None)


def _address(parts: list[Segment]) -> Candidate | None:
    if not parts or not re.search(r"\d", " ".join(p.text for p in parts)):
        return None
    return Candidate(
        ", ".join(p.text.strip(" ,") for p in parts),
        "found",
        tuple(e for p in parts for e in _evidence(p)),
    )


_COLUMNS = {
    "description": r"desc|item|product|service|particular|artikel|bezeichnung|d[ée]signation|omschrijving|concept|details",
    "quantity": r"qty|quantity|menge|quantit|aantal|cant|hours|units?$",
    "unit_price": r"unit.?(?:price|cost)|price|rate|einzelpreis|prix|prijs|precio",
    "amount": r"amount|total|betrag|montant|bedrag|importe|ext",
}


def _is_table_head(ln: Line) -> bool:
    """ "Description   Qty   Amount": short cells, and two of them name a column. Not a line of an address."""
    names = [
        k for k, pat in _COLUMNS.items() if any(re.match(rf"\W*(?:{pat})", s.text, re.I) for s in ln.segments)
    ]
    return len(names) > 1 and len(ln.segments) > 1 and not any(re.search(r"\d", s.text) for s in ln.segments)


def table_items(ir: dict[str, Any]) -> list[dict[str, str | None]]:
    """Rows of every table whose header names a description and an amount column."""
    items: list[dict[str, str | None]] = []
    for t in ir["tables"]:
        grid: dict[int, dict[int, str]] = {}
        for c in t["cells"]:
            grid.setdefault(c["row"], {})[c["col"]] = c["text"].strip()
        for head in sorted(grid)[:3]:
            cols: dict[str, int] = {}
            for key, pat in _COLUMNS.items():
                for col, text in sorted(grid[head].items(), reverse=key == "amount"):
                    if col not in cols.values() and re.search(pat, text, re.I):
                        cols[key] = col
                        break
            if "description" in cols and "amount" in cols:
                break
        else:
            continue
        for r in sorted(k for k in grid if k > head):
            row = {k: (grid[r].get(c) or None) for k, c in cols.items()}
            desc = row.get("description")
            if not desc or parse_amount(row.get("amount")) is None or _is_total(desc):
                continue
            items.append({k: row.get(k) for k in ("description", "quantity", "unit_price", "amount")})
    return items


_TOTAL_WORD = re.compile(
    r"tax(es)?|vat|gst|pb1|cash|change|service|svc|charges?|chg|total|amount|due|paid|payable|"
    r"incl|excl|inclusive|exclusive|including|excluding|rm|rp|idr|myr|usd|eur|gbp"
)


def _is_total(text: str) -> bool:
    """A totals line, not a row or heading that starts alike ("Tax consulting", "TAX INVOICE")."""
    if re.match(
        r"\W*(sub\s?-?\s?t(?:ota|t)l|total|grand|balance|amount due|t?tl|netto|tunai|jumlah|\d{1,2} total(?=\W*[\d.,]*$))\b",
        text,
        re.I,
    ):
        return True
    if not re.match(r"\W*(tax|vat|gst|cash|change|service|svc|pb1)\b", text, re.I):
        return False
    return all(_TOTAL_WORD.fullmatch(w) for w in re.findall(r"pb1|[^\W\d_]+", text.lower()))


_RECEIPT_HEADING = re.compile(r"\b(tel|fax|no|date|table|reg|invoice|receipt|gst|vat|cashier)\b", re.I)


def receipt_items(lines: list[Line]) -> list[dict[str, str | None]]:
    """Receipt rows: text then an amount at the right edge, above the first total line."""
    items: list[dict[str, str | None]] = []
    above: str | None = None  # a name on its own line, with "2 x 4.00  8.00" under it
    for ln in lines:
        text = " ".join(s.text for s in ln.segments)
        if _is_total(text):
            break
        m = _ITEM.match(text)
        if m and (parse_date(text)[0] or _RECEIPT_HEADING.search(m["d"])):
            m, above = None, None
        if m and not re.match(r"\W*items?\b\W*\d*$", m["d"], re.I):
            items.append(_split_item(m["d"], m["q"], m["a"]))
            above = None
        elif above and (m := _NUMBERS_ONLY.match(text)):
            items.append(_item(above, m["q"], m["p"], m["a"]))
            above = None
        else:
            plain = len(ln.segments) == 1 and re.search(r"[^\W\d]{3}", text)
            above = text if plain and not _RECEIPT_HEADING.search(text) else None
    return items


_PRINTED = r"[^\sA-Za-z\d]{0,3}\d[\d.,]{2,}"
_ITEM = re.compile(rf"(?P<q>\d{{1,3}}\s?[xX]?\s)?\s*(?P<d>.*?[^\W\d]{{2}}.*?)\s+(?P<a>{_PRINTED})$")
_NUMBERS_ONLY = re.compile(
    rf"(?P<q>\d{{1,3}})(?:\s?(?:[xX*@]|pcs?)\s?[@xX]?\s*|\s+)(?P<p>{_PRINTED})\s+(?P<a>{_PRINTED})$"
)
_AFTER_NAME = re.compile(
    rf"\s+(?:(?P<q>\d{{1,3}})\s?[xX]?\s*@?\s*(?P<p>{_PRINTED})|@\s*(?P<p2>{_PRINTED})|(?P<q2>\d)\s?[xX]?)$"
)


def _split_item(desc: str, qty: str | None, amount: str) -> dict[str, str | None]:
    """ "Latte @25,000", "Tea 1x 12,500" and "Tea 1": quantity and price can follow the name."""
    desc = re.sub(r"\s+(?:Rp|RM|IDR)\.?$", "", desc.strip())
    price = None
    if (m := _AFTER_NAME.search(desc)) and re.search(r"[^\W\d]{2}", desc[: m.start()]):
        own = m["q"] or m["q2"]
        if not (qty and own):  # "2 PAKET CHICKEN 4": the quantity is in front, so 4 is part of the name
            desc, qty, price = desc[: m.start()], qty or own, m["p"] or m["p2"]
    return _item(desc, qty, price, amount)


def _item(desc: str, qty: str | None, price: str | None, amount: str) -> dict[str, str | None]:
    return {
        "description": desc.strip(),
        "quantity": re.sub(r"\D", "", qty) if qty else None,
        "unit_price": price.strip("@€$·*") if price else None,
        "amount": amount.strip("@€$·*"),
    }


def _sender_line(lines: list[Line], name: str) -> tuple[int, Segment] | None:
    """A window envelope (DIN 5008) has "Name · street · town" in small print above the addressee."""
    for i, ln in enumerate(lines[:12]):
        for s in ln.segments[:1]:
            if re.match(rf"{re.escape(name)}\s*[·•|]\s*\S", s.text) and re.search(r"\d", s.text):
                return i, s
    return None


def _split_tax(lines: list[Line], found: Candidate, pattern: str) -> Candidate:
    """ "VAT 7%  20.00 / VAT 19%  30.00": the tax is the sum of the rates printed one under another."""
    rate = re.compile(rf"\W{{0,3}}(?:{pattern})", re.I)
    run: list[tuple[str, Segment]] = []
    for ln in lines:
        text = ln.text
        pct = re.search(r"(\d[\d.,]*)\s?%", text)
        money = _money_in(ln.segments[-1].text) if len(ln.segments) > 1 else None
        if rate.match(text) and pct and money:
            run.append((money, ln.segments[-1]))
        elif len(run) > 1:
            break
        else:
            run = []
    amounts = [parse_amount(t) for t, _ in run]
    if len(run) < 2 or found.value not in [t for t, _ in run] or None in amounts:
        return found
    total = sum((a for a in amounts if a is not None), Decimal(0))
    return Candidate(f"{total:f}", "found", tuple(e for _, s in run for e in _evidence(s)))


class RulesExtractor:
    name = "rules-baseline"

    def versions(self) -> dict[str, str]:
        return {"extractor": self.name, "rules": VERSION, "schema": SCHEMAS}

    def extract(self, ir: dict[str, Any], doc_type: str) -> Extraction:
        missing = Candidate(None, "not_found")
        names = field_names(doc_type)
        if doc_type == "contract":
            return extract_contract(ir)
        lines = build_lines(ir)
        money = _before_tax_summary(lines) if doc_type == "receipt" else lines
        fields = {n: find_labelled(money if n in MONEY else lines, n, p) for n, p in LABELS[doc_type].items()}
        issuer, addr = (
            ("vendor_name", "vendor_address")
            if doc_type == "invoice"
            else ("merchant_name", "merchant_address")
        )
        if doc_type == "receipt":
            fields["total_amount"] = _total_after_rounding(money) or fields["total_amount"]
            fields[issuer], fields[addr] = _receipt_header(lines)
        customer = _party_column(lines, _BLOCK_LABEL) if doc_type == "invoice" else []
        supplier = _party_column(lines, _SUPPLIER) if doc_type == "invoice" else []
        if doc_type == "invoice" and not supplier:
            remit = _party_column(lines, _REMIT)
            supplier = remit if remit and _plain(remit[0].text) and not _NOT_NAME.match(remit[0].text) else []
        billing = _billing_block(lines) if doc_type == "invoice" and not customer else []
        customer = customer or billing
        if supplier:
            first = supplier[0]
            top = next(((i, first) for i, ln in enumerate(lines) if first in ln.segments), None)
        else:
            top = _top_name(lines, customer)
        if top and not fields.get(issuer):
            # "ACME SDN BHD (1248717-W)": the registration number is not part of the name.
            name = re.sub(r"\s*\(\W*\d[\w\-]*\W*$", "", top[1].text)
            fields[issuer] = _candidate(name, top[1])
            fields[addr] = _address_below(lines, *top)
        if doc_type == "invoice":
            self._invoice_extras(lines, fields, customer, supplier)
            if billed := _billed(billing):
                fields["customer_name"], fields["customer_address"] = billed
            _net_of_commission(lines, fields)
            fields.update(_tax_after_commission(lines))
            *own, _order = LABELS["invoice"]["invoice_number"]
            if find_labelled(lines, "invoice_number", tuple(own)) is None:
                fields["invoice_number"] = _bare_invoice_number(lines) or fields["invoice_number"]
            items = table_items(ir)
        else:
            if fields.get("date") is None:
                fields["date"] = next(
                    (_candidate(s.text, s) for ln in lines for s in ln.segments if parse_date(s.text)[0]),
                    None,
                )
            items = table_items(ir) or receipt_items(lines)
        return Extraction(doc_type, {n: fields.get(n) or missing for n in names}, items)

    @staticmethod
    def _invoice_extras(
        lines: list[Line],
        fields: dict[str, Candidate | None],
        customer: list[Segment],
        supplier: list[Segment],
    ) -> None:
        vendor = fields.get("vendor_name")
        sender = _sender_line(lines, str(vendor.value)) if vendor else None
        if vendor and sender:
            i, s = sender
            rest = re.sub(rf"^{re.escape(str(vendor.value))}\s*[·•|]\s*", "", s.text)
            fields["vendor_address"] = _candidate(re.sub(r"\s*[·•|]\s*", ", ", rest), s)
            if fields.get("customer_name") is None and (to := below(lines, i, s)):
                fields["customer_name"] = _candidate(to[0].text, to[0])
        name = fields.get("customer_name")
        if name and name.evidence:
            quoted = name.evidence
            places = [(i, s) for i, ln in enumerate(lines) for s in ln.segments if _evidence(s) == quoted]
            if places:
                fields["customer_address"] = _address_below(lines, *places[0])
        # The customer's own tax number is printed too, with the same label.
        own = [Line(s.page, (s,)) for s in supplier] if supplier else _without(lines, customer)
        fields["vendor_tax_id"] = find_labelled(own, "vendor_tax_id", LABELS["invoice"]["vendor_tax_id"])
        if tax := fields.get("tax_total"):
            fields["tax_total"] = _split_tax(lines, tax, LABELS["invoice"]["tax_total"][0])
        if fields.get("currency") is None:
            for k in ("total_amount", "amount_due", "subtotal"):
                c = fields.get(k)
                if c is None:
                    continue
                code = next((parse_currency(e.quote) for e in c.evidence), None)
                # A bare "$" is passed on as printed: validation decides which dollar, or asks.
                if code or any("$" in e.quote for e in c.evidence):
                    fields["currency"] = Candidate(code or "$", "found", c.evidence)
                    break


def _bare_invoice_number(lines: list[Line]) -> Candidate | None:
    """ "Invoice   2041877-1", above "Invoice Date": a title "INVOICE" can have a postcode next to it."""
    for i, ln in enumerate(lines):
        for s, after in pairwise(ln.segments):
            if not re.fullmatch(r"\W*invoice\W*", s.text, re.I) or parse_date(after.text)[0]:
                continue
            v = _ident(after.text)
            under = below(lines, i, s)
            if (
                v
                and len(re.findall(r"\d", v)) >= 4
                and under
                and re.match(r"\W*invoice ", under[0].text, re.I)
            ):
                return _candidate(v, after)
    return None


def _net_of_commission(lines: list[Line], fields: dict[str, Candidate | None]) -> None:
    """An agency keeps its commission: "Net Total" below it is what is due, not a subtotal before tax."""
    if not any(re.match(r"\W*(?:less )?agency comm", s.text, re.I) for ln in lines for s in ln.segments):
        return
    net = find_labelled(lines, "subtotal", (r"net (?:total|amount)(?! due)|total net",))
    if net and net == fields.get("subtotal"):
        fields["amount_due"] = fields.get("amount_due") or net
        fields["subtotal"] = find_labelled(lines, "subtotal", (r"sub\s?-?total",))


_NET = re.compile(r"\W*(?:net (?:total|amount)(?: due)?|total net|net due)\b", re.I)
_TAX_ROW = re.compile(r"\b(?:tax(?:es)?|vat|gst|hst|pst|qst|tva|iva)\b(?!\W*(?:id|no|number|reg\w*)\b)", re.I)
_TO_PAY = re.compile(
    r"\W*(?:(?:total |invoice )?amount due|(?:grand |invoice )?total(?: due)?|balance due)\b", re.I
)


def _tax_after_commission(lines: list[Line]) -> dict[str, Candidate]:
    """ "Net Amount Due  850.00 / State Tax 4%  34.00 / Amount Due  884.00" under an agency's commission.

    The net is then the sum before tax, and the last amount the one to pay. The labels vary, so this is
    only believed if the sum is right.
    """
    rows = [
        (ln, ln.segments[-1], money)
        for ln in lines
        if len(ln.segments) > 1 and (money := _money_in(ln.segments[-1].text))
    ]
    commission = next(
        (k for k, (ln, _, _) in enumerate(rows) if re.match(r"\W*(?:less )?agency comm", ln.text, re.I)), None
    )
    if commission is None:
        return {}
    net: tuple[str, Segment] | None = None
    taxes: list[tuple[str, Segment]] = []
    for ln, seg, money in rows[commission + 1 :]:
        if net is None:
            net = (money, seg) if _NET.match(ln.text) else None
        elif _TAX_ROW.search(ln.text) and not _TO_PAY.match(ln.text):
            taxes.append((money, seg))
        elif taxes and _TO_PAY.match(ln.text):
            amounts = [parse_amount(t) for t, _ in (net, *taxes)]
            known = [a for a in amounts if a is not None]
            if len(known) < len(amounts) or sum(known) != parse_amount(money):
                return {}
            tax = taxes[0][0] if len(taxes) == 1 else f"{sum(known[1:]):f}"
            return {
                "subtotal": _candidate(*net),
                "tax_total": Candidate(tax, "found", tuple(e for _, s in taxes for e in _evidence(s))),
                "amount_due": _candidate(money, seg),
            }
        else:
            return {}
    return {}


def _without(lines: list[Line], skip: Collection[Segment]) -> list[Line]:
    kept = [Line(ln.page, tuple(s for s in ln.segments if s not in skip)) for ln in lines]
    return [ln for ln in kept if ln.segments]
