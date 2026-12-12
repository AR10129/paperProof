"""Baseline without a model: labels, positions and patterns (ADR-0021).

Deliberately simple and general: no per-vendor templates. It runs in milliseconds, costs
nothing and gives every later extractor a number to beat.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from paperproof_worker.extract.layout import Line, Segment, below, build_lines
from paperproof_worker.extract.types import SCHEMA_VERSION, Candidate, Evidence, Extraction, field_names
from paperproof_worker.normalize import parse_amount, parse_currency, parse_date

VERSION = "rules.v2"

_NO = r"(?:no|nr|num|number|#|id|ref)\b\.?|#"
LABELS: dict[str, dict[str, tuple[str, ...]]] = {
    "invoice": {
        "invoice_number": (
            rf"(?:tax )?(?:invoice|credit note|credit memo|bill|order|document)\s*(?:{_NO})",
            r"rechnungs-?\s?(?:nr|nummer)\.?",
            r"(?:facture|factura|factuur)\s?(?:n[°ºo]\.?|nummer|nr\.?)",
            r"inv\.?\s*(?:no|#)\.?",
        ),
        "po_number": (rf"(?:p\.?\s?o\.?|purchase order)\s*(?:{_NO})", r"your (?:order|ref(?:erence)?)\b"),
        "invoice_date": (
            r"(?:invoice|issue|order|document|bill|credit note) date",
            r"date of issue|date issued|issued(?: on)?",
            r"rechnungsdatum|date de facture|fecha(?: de factura)?|factuurdatum|datum",
            r"date",
        ),
        "due_date": (
            r"(?:payment )?due(?: date| by| on)|pay(?:ment)? by",
            r"f[aä]llig(?:keit)?(?:sdatum| am)?|[eé]ch[eé]ance|vencimiento|vervaldatum",
        ),
        "vendor_tax_id": (
            r"(?:vat|gst|tax|abn|ein|ust|tva|btw|nif|cif)[\s-]*(?:reg(?:istration)?\.?)?\s*(?:no|nr|number|id|idnr)?\.?(?: no\.?)?",
        ),
        "customer_name": (
            r"bill(?:ed)? to|sold to|invoice to|customer(?: name)?|client",
            r"advertiser(?: name)?",
            r"rechnung an|rechnungsempf\w*|factur[eé] [aà]|destinataire|cliente|klant",
        ),
        "subtotal": (r"sub\s?-?total|net (?:total|amount)|total (?:net|excl\w*|ht)|zwischensumme|netto",),
        "tax_total": (
            r"(?:total )?(?:sales tax|vat|gst|hst|tax(?:es)?|mwst|ust|tva|iva|btw)(?!\W*(?:no|nr|id|idnr|reg\w*|number|invoice)\b)(?: (?:total|amount))?(?:\s*\(?@?\s*[\d.,]+\s?%\)?)?",
        ),
        "total_amount": (
            r"gross (?:amount|total|billing|order)(?: amount)?|(?:order|contract|invoice) gross",
            r"grand total|total (?:amount|incl\w*|ttc|gross|invoice)|(?:invoice|order|contract) total|gesamt(?:betrag|summe)",
            r"totals?",
        ),
        "amount_due": (
            r"(?:amount|balance|total) (?:due|payable)|balance|zahlbetrag|zu zahlen|[àa] payer|te betalen|net due",
        ),
        "payment_terms": (r"(?:payment )?terms(?: of payment)?|zahlungsbedingungen",),
        "currency": (r"currency|w[aä]hrung|devise",),
    },
    "receipt": {
        "date": (r"(?:invoice |receipt |bill )?date(?:\s*/?\s*time)?|tgl|tanggal",),
        "subtotal": (r"sub\s?-?\s?total(?: \(?(?:excl|before)[^\d]*)?",),
        "tax_total": (
            r"(?:total )?(?:tax|gst|pb1|ppn|vat|pajak|p\.?b\.?1)(?: (?:amount|payable|total))?(?:\s*\(?@?\s*[\d.,]+\s?%\)?)?",
        ),
        "total_amount": (
            r"(?:grand|nett?) total|total (?:amount )?(?:payable|due)|total (?:sales )?\(?(?:incl|inclusive)[^\d]*|amount due",
            r"rounded total(?: \(rm\))?|total (?:amount|rm|\(rm\)|sales|bill|idr|rp)|ttl",
            r"total",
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
    r"^(tax )?(invoice|receipt|bill|credit note|purchase order|order|page|date|contract|statement|"
    r"original|copy|cash|facture|rechnung|factura|factuur|www|tel|phone|fax)\b",
    re.I,
)


_LABEL_WORDS = re.compile(r"\b(date|number|code|ref|revision|no|id|ship to|\w+datum|\w+nr)\b", re.I)


def _candidate(value: str, seg: Segment) -> Candidate:
    return Candidate(value, "found", (Evidence(seg.block_id, seg.text),))


# Punctuation between a label and its value. "Total: -12.00": a minus that follows a space or colon
# and touches the number belongs to the value; "Total - 12.00" and "Total-12.00" are separators.
_SEPARATOR = re.compile(r"(?:[ :.#–\t]|-(?!(?<=[ :\t]-)(?:(?:[$€£]|RM|Rp\.?|[A-Z]{3})\s?)?\d))+")


def _label_rest(seg: Segment, pattern: str, money: bool = False) -> str | None:
    """What follows the label if the segment starts with it, else None."""
    m = re.match(rf"\W{{0,3}}(?:{pattern})(?![a-z])", seg.text, re.I)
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
    m = re.match(r"[A-Z]{0,4}[\s\-]?\d[\dA-Z .\-]{5,}", text)
    return m.group(0).strip() if m else None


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
    return _plain


_BLOCK_LABEL = (
    r"\W*(?:bill(?:ed)? to|sold to|invoice to|rechnung an|rechnungsempf\w*|factur[eé] [aà]|destinataire)\b"
)


def _places(lines: list[Line], i: int, j: int, name: str, pattern: str) -> list[tuple[str, Segment]]:
    """Where the value of a label can be: after it in the segment, to its right, or below it."""
    ln, seg = lines[i], lines[i].segments[j]
    right = ln.segments[j + 1 :]
    rest = _label_rest(seg, pattern, name in MONEY)
    if rest is None:
        # "Remit to: ...  Advertiser | Civic Nebraska": the label closes a longer segment.
        if name == "customer_name" and right and re.search(rf"\s(?:{pattern})\W*$", seg.text, re.I):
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
    if name not in MONEY or len(ln.segments) < 3:  # below a table header is a row, not the total
        out += [(s.text, s) for s in below(lines, i, seg)]
    return out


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


def _top_name(lines: list[Line]) -> tuple[int, Segment] | None:
    """The issuer is usually the first company-like or largest text at the top of page one."""
    top = [(i, s) for i, ln in enumerate(lines[:12]) if ln.page == 1 for s in ln.segments[:1]]
    ok = [
        (i, s)
        for i, s in top
        if len(re.findall(r"[^\W\d]", s.text)) >= 4
        and not s.text.endswith(":")
        and not _NOT_NAME.match(s.text)
    ][:6]
    if company := [t for t in ok if _COMPANY.search(t[1].text)]:
        return company[0]
    # A line with digits is more likely an address than a name.
    return max(ok, key=lambda t: (not re.search(r"\d", t[1].text), t[1].height)) if ok else None


_AFTER_ADDRESS = re.compile(
    r"\b(tel|phone|fax|e-?mail|vat|gst|tax|ust|tva|iva|btw|www|invoice|date|reg|receipt|cash|sales|mobile)\b|@|\+\d",
    re.I,
)


def _address_below(lines: list[Line], i: int, seg: Segment, max_lines: int = 4) -> Candidate | None:
    parts: list[Segment] = []
    for s in below(lines, i, seg, max_lines=max_lines + 1, max_gap=1.5):
        if not parts and re.fullmatch(r"\W*[\w\-]*\d[\w\-]*\W*", s.text):  # a registration number
            continue
        if len(parts) == max_lines or _AFTER_ADDRESS.search(s.text):
            break
        parts.append(s)
    if not parts or not re.search(r"\d", " ".join(p.text for p in parts)):
        return None
    return Candidate(
        ", ".join(p.text.strip(" ,") for p in parts),
        "found",
        tuple(Evidence(p.block_id, p.text) for p in parts),
    )


_COLUMNS = {
    "description": r"desc|item|product|service|particular|artikel|bezeichnung|d[ée]signation|omschrijving|concept|details",
    "quantity": r"qty|quantity|menge|quantit|aantal|cant|hours|units?$",
    "unit_price": r"unit.?(?:price|cost)|price|rate|einzelpreis|prix|prijs|precio",
    "amount": r"amount|total|betrag|montant|bedrag|importe|ext",
}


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
    if re.match(r"\W*(sub\s?-?total|total|grand|balance|amount due)\b", text, re.I):
        return True
    if not re.match(r"\W*(tax|vat|gst|cash|change|service|pb1)\b", text, re.I):
        return False
    return all(_TOTAL_WORD.fullmatch(w) for w in re.findall(r"pb1|[^\W\d_]+", text.lower()))


_RECEIPT_HEADING = re.compile(r"\b(tel|fax|no|date|table|reg|invoice|receipt|gst|vat|cashier)\b", re.I)


def receipt_items(lines: list[Line]) -> list[dict[str, str | None]]:
    """Receipt rows: text then an amount at the right edge, above the first total line."""
    items: list[dict[str, str | None]] = []
    for ln in lines:
        text = " ".join(s.text for s in ln.segments)
        if _is_total(text):
            break
        m = re.match(
            r"(?P<q>\d{1,3}\s?[xX]?\s)?\s*(?P<d>.*?[^\W\d]{2}.*?)\s+(?P<a>[^\sA-Za-z]{0,3}\d[\d.,]{2,})$",
            text,
        )
        if not m or parse_date(text)[0] or _RECEIPT_HEADING.search(m["d"]):
            continue
        qty = re.sub(r"\D", "", m["q"]) if m["q"] else None
        items.append(
            {"description": m["d"], "quantity": qty, "unit_price": None, "amount": m["a"].strip("@€$")}
        )
    return items


_US = (
    "Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|Hawaii|Idaho|"
    "Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|"
    "Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|"
    "North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|"
    "South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming"
)
_DATE_TEXT = (
    r"(?:\d{1,2}(?:st|nd|rd|th)?\s+(?:day\s+of\s+)?[A-Z][a-z]+,?\s+\d{4}|[A-Z][a-z]+\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}"
    r"|\d{1,2}/\d{1,2}/\d{2,4})"
)


def _contract_text(ir: dict[str, Any]) -> tuple[str, list[tuple[int, dict[str, Any]]]]:
    parts: list[str] = []
    starts: list[tuple[int, dict[str, Any]]] = []
    pos = 0
    for b in sorted(ir["blocks"], key=lambda b: b["reading_order"]):
        t = re.sub(r"\s+", " ", b["text"]).strip()
        if b["boilerplate"] or not t:
            continue
        starts.append((pos, b))
        parts.append(t)
        pos += len(t) + 1
    return " ".join(parts), starts


_NUMBERS = dict(one=1, two=2, three=3, four=4, five=5, six=6, seven=7, ten=10, twelve=12, eighteen=18)
_PARTY_END = r",? (?:a|an|with|having|whose|located|and its|on behalf|organized|individually)\b|\(|;"


def _clean_party(s: str) -> str | None:
    quotes = ' ,"\u201c\u201d'
    s = re.split(_PARTY_END, s)[0].strip(quotes)
    s = re.sub(r"^(?:by and )?(?:between|among)\s+|^(?:and|the)\s+", "", s, flags=re.I).strip(quotes)
    if not re.search(r"\b(?:inc|ltd|co|corp|l\.p|n\.a|s\.a)\.$", s, re.I):  # the sentence's full stop
        s = s.rstrip(".")
    if re.fullmatch(r"(?:company|employee|party|parties|undersigned|recipient|discloser|us|you)", s, re.I):
        return None  # a defined term, not a name
    return s if 3 <= len(s) <= 80 and re.search(r"[A-Z]", s) else None


def contract_fields(ir: dict[str, Any]) -> dict[str, Candidate]:
    text, starts = _contract_text(ir)
    out: dict[str, Candidate] = {}

    def add(name: str, value: str | list[str], start: int, end: int) -> None:
        block = next((b for p, b in reversed(starts) if p <= start), None)
        ev = (Evidence(block["block_id"], text[start:end]),) if block else ()
        out[name] = Candidate(value, "found", ev)

    for b in (b for _, b in starts[:8]):
        t = re.sub(r"\s+", " ", b["text"]).strip()
        if re.search(r"agreement|contract|amendment|lease|license|addendum", t, re.I) and len(t) <= 120:
            out["title"] = Candidate(t, "found", (Evidence(b["block_id"], t),))
            break
    place = rf"(?:the )?(?:(?:State|Commonwealth|Province|Republic) of )?(?P<p>{_US}|[A-Z][a-z]+(?: [A-Z][a-z]+)?)"
    laws = [m for m in re.finditer(rf"laws? of {place}", text) if m["p"] != "United States"]
    # The governing-law clause says so; other mentions ("patent laws of ...") do not.
    laws.sort(
        key=lambda m: not re.search(r"govern|constru|interpret", text[max(0, m.start() - 160) : m.start()])
    )
    if m := laws[0] if laws else re.search(rf"\b(?P<p>{_US}) law\b", text):
        add("governing_law", m["p"], m.start(), m.end())
    if m := re.search(
        rf"(?:effective(?: date)?(?: is| as of|:)?|dated(?: as of)?|as of|made (?:this|on)|entered into (?:on|this))"
        rf"(?: the)?\W{{0,3}}(?P<d>{_DATE_TEXT})",
        text,
        re.I,
    ):
        add("effective_date", m["d"], m.start(), m.end())
    if m := re.search(
        rf"(?:expires?|terminates?|expiration date|until|through)\s(?:on |is |as of )?(?P<d>{_DATE_TEXT})",
        text,
        re.I,
    ):
        add("expiration_date", m["d"], m.start(), m.end())
    if m := re.search(
        rf"(?:(?:period|term) of|(?:terminate|expire|continue|remain)\w*[^.;]{{0,40}}?)\s+"
        rf"(?P<n>\d+|{'|'.join(_NUMBERS)})\b\s*(?:\(\d+\))?[\s-]*(?P<u>year|month)",
        text,
        re.I,
    ):
        n = int(m["n"]) if m["n"].isdigit() else _NUMBERS[m["n"].lower()]
        add("term", f"{n} {m['u'].lower()}{'' if n == 1 else 's'}", m.start(), m.end())
    if m := re.search(r"\b(?:between|among)\b:? (?P<a>.{3,300}?)\band\b (?P<b>.{3,160})", text[:6000]):
        parties = [p for p in (_clean_party(m["a"]), _clean_party(m["b"])) if p]
        if parties:
            add("parties", parties, m.start(), m.end())
    return out


class RulesExtractor:
    name = "rules-baseline"

    def versions(self) -> dict[str, str]:
        return {"extractor": self.name, "rules": VERSION, "schema": SCHEMA_VERSION}

    def extract(self, ir: dict[str, Any], doc_type: str) -> Extraction:
        missing = Candidate(None, "not_found")
        names = field_names(doc_type)
        if doc_type == "contract":
            found = contract_fields(ir)
            return Extraction(
                doc_type,
                {n: found.get(n, Candidate([], "not_found") if n == "parties" else missing) for n in names},
            )
        lines = build_lines(ir)
        fields = {n: find_labelled(lines, n, p) for n, p in LABELS[doc_type].items()}
        issuer, addr = (
            ("vendor_name", "vendor_address")
            if doc_type == "invoice"
            else ("merchant_name", "merchant_address")
        )
        if top := _top_name(lines):
            # "ACME SDN BHD (1248717-W)": the registration number is not part of the name.
            name = re.sub(r"\s*\(\W*\d[\w\-]*\W*$", "", top[1].text)
            fields[issuer] = _candidate(name, top[1])
            fields[addr] = _address_below(lines, *top)
        if doc_type == "invoice":
            self._invoice_extras(lines, fields)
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
    def _invoice_extras(lines: list[Line], fields: dict[str, Candidate | None]) -> None:
        customer = fields.get("customer_name")
        if customer and customer.evidence:
            quote = customer.evidence[0].quote
            for i, ln in enumerate(lines):
                if seg := next((s for s in ln.segments if s.text == quote), None):
                    fields["customer_address"] = _address_below(lines, i, seg)
                    break
        if fields.get("currency") is None:
            for k in ("total_amount", "amount_due", "subtotal"):
                c = fields.get(k)
                code = next((parse_currency(e.quote) for e in c.evidence), None) if c else None
                if c and code:
                    fields["currency"] = Candidate(code, "found", c.evidence)
                    break
