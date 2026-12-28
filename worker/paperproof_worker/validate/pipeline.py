"""Raw extraction + IR -> normalized values, grounded evidence, flags. No model, no I/O."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from paperproof_worker.extract.types import Candidate, Extraction
from paperproof_worker.normalize import (
    DAYS_PER,
    infer_dayfirst,
    parse_amount,
    parse_currency,
    parse_date,
    parse_duration,
)
from paperproof_worker.validate.contract import contract_flags
from paperproof_worker.validate.ground import DATES, MIN_SCORE, score_evidence, value_in_quote
from paperproof_worker.validate.rules import lines_match_subtotal, tolerance, total_adds_up

RULE_VERSION = "validate.v4"  # v2: contract rules; v3: quotes across table cells; v4: tax after a commission
MONEY = ("subtotal", "tax_total", "total_amount", "amount_due")
REQUIRED = {"invoice": ("invoice_number", "vendor_name", "total_amount"), "receipt": ("total_amount",)}


@dataclass
class ValidatedField:
    value: Any  # normalized; None unless status is found or ambiguous
    raw_value: Any
    status: str  # found | not_found | ambiguous
    evidence: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)  # why a person should look at it
    origin: dict[str, Any] | None = None  # contracts: the part it is from and what it replaced


@dataclass
class Flag:
    code: str
    severity: str  # low | medium | high
    message: str
    fields: tuple[str, ...] = ()
    evidence: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Validated:
    fields: dict[str, ValidatedField]
    line_items: list[dict[str, Any]]
    flags: list[Flag]


def _text(ir: dict[str, Any]) -> str:
    return "\n".join(str(b["text"]) for b in ir["blocks"])


def _evidence(c: Candidate, blocks: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for e in c.evidence:
        b = blocks.get(e.block_id)
        out.append(
            {
                "block_id": e.block_id,
                "page": b["page_no"] if b else None,
                "bbox": _quote_bbox(e.quote, b) if b else None,
                "quote": e.quote,
                "grounding_score": round(score_evidence(e.quote, b), 1),
            }
        )
    return out


def _quote_bbox(quote: str, block: dict[str, Any]) -> list[float]:
    """The box of the quoted words, so a reviewer sees the value and not a whole table."""
    words = re.findall(r"\w+", quote.casefold())
    spans = block.get("spans") or []
    tokens = [(w, i) for i, s in enumerate(spans) for w in re.findall(r"\w+", s["text"].casefold())]
    n = len(words)
    for k in range(len(tokens) - n + 1) if n else ():
        if [t[0] for t in tokens[k : k + n]] == words:
            boxes = [spans[i]["bbox"] for i in {t[1] for t in tokens[k : k + n]}]
            return [
                min(b[0] for b in boxes),
                min(b[1] for b in boxes),
                max(b[2] for b in boxes),
                max(b[3] for b in boxes),
            ]
    return [float(x) for x in block["bbox"]]


def _money(d: Decimal, currency: str | None) -> dict[str, str | None]:
    return {"amount": f"{d:f}", "currency": currency}


def validate(ext: Extraction, ir: dict[str, Any]) -> Validated:
    blocks = {b["block_id"]: b for b in ir["blocks"]}
    dayfirst = infer_dayfirst(_text(ir))
    flags: list[Flag] = []
    currency, currency_problem = _currency(ext, ir)
    amounts: dict[str, Decimal] = {}
    fields: dict[str, ValidatedField] = {}

    for name, c in ext.fields.items():
        raw = c.value
        if c.status == "not_found" or raw is None or not str(raw).strip():
            fields[name] = ValidatedField(None, None, "not_found")
            continue
        f = ValidatedField(raw, raw, c.status, _evidence(c, blocks), origin=c.origin)
        fields[name] = f
        text = str(raw)
        if name in MONEY:
            d = parse_amount(text)
            printed = [x for e in c.evidence if (x := parse_currency(e.quote))]
            f.value = _money(d, printed[0] if printed else currency) if d is not None else None
            if d is not None:
                amounts[name] = d
        elif name in DATES:
            f.value, unsure = parse_date(text, dayfirst)
            if unsure:
                f.status = "ambiguous"
                f.problems.append("AMBIGUOUS_DATE")
        elif name == "currency":
            f.value = currency
            if currency is None:
                f.status = "ambiguous"
        elif name == "renewal_notice_days":
            d_u = parse_duration(text)
            f.value = d_u[0] * DAYS_PER[d_u[1]] if d_u else None
        elif isinstance(raw, str):
            f.value = re.sub(r"\s+", " ", raw).strip()
        if f.value is None and name != "currency":
            f.status = "ambiguous"
            f.problems.append("UNREADABLE_VALUE")
        grounded = any(
            e["grounding_score"] >= MIN_SCORE
            and (name == "currency" or not isinstance(raw, str) or value_in_quote(name, raw, e["quote"]))
            for e in f.evidence
        ) or (_grounded_sum if name in MONEY else _grounded_in_parts)(name, raw, f.evidence)
        if not grounded:
            f.status = "ambiguous"
            f.problems.append("UNGROUNDED")

    if ext.doc_type in REQUIRED:
        if currency_problem and amounts:
            flags.append(currency_problem)
        items = _line_items(ext, currency)
        flags += _rules(ext.doc_type, fields, amounts, items, ir)
    else:
        items = []
        flags += contract_flags(fields, ext.structure, Flag)
    for name, f in fields.items():
        for p in f.problems:
            flags.append(
                Flag(
                    p,
                    "medium" if p != "UNGROUNDED" else "high",
                    _PROBLEMS[p].format(name),
                    (name,),
                    f.evidence,
                )
            )
    return Validated(fields, items, flags)


_PROBLEMS = {
    "AMBIGUOUS_DATE": "{} could be day-first or month-first; nothing in the document decides",
    "UNREADABLE_VALUE": "{} was found but is not a readable value",
    "UNGROUNDED": "the evidence given for {} does not contain the value",
}


def _grounded_sum(name: str, raw: Any, evidence: list[dict[str, Any]]) -> bool:
    """Tax at two rates is printed as two amounts; the value is right if it is their sum."""
    parts = [parse_amount(e["quote"]) for e in evidence]
    known = [p for p in parts if p is not None]
    return (
        len(known) == len(evidence) > 1
        and all(e["grounding_score"] >= MIN_SCORE for e in evidence)
        and sum(known, Decimal(0)) == parse_amount(str(raw))
    )


def _grounded_in_parts(name: str, raw: Any, evidence: list[dict[str, Any]]) -> bool:
    """An address is read from several lines: each must be real, and together hold the value."""
    if not isinstance(raw, str) or len(evidence) < 2:
        return False
    return all(e["grounding_score"] >= MIN_SCORE for e in evidence) and value_in_quote(
        name, raw.replace(",", " "), " ".join(e["quote"] for e in evidence).replace(",", " ")
    )


def _currency(ext: Extraction, ir: dict[str, Any]) -> tuple[str | None, Flag | None]:
    """ISO code from the stated currency, the amounts, or the rest of the document. '$' alone is
    not a code: it is resolved by a code or country in the document, or stays unknown."""
    text = _text(ir)
    quotes = [e.quote for n in MONEY if (c := ext.fields.get(n)) for e in c.evidence]
    stated = ext.fields.get("currency")
    printed = [str(stated.value)] if stated and stated.value else []
    codes = {code for q in (*printed, *quotes) if (code := parse_currency(q))}
    if len(codes) > 1:
        return None, Flag(
            "MIXED_CURRENCY", "high", f"amounts are in different currencies: {', '.join(sorted(codes))}"
        )
    if codes:
        return codes.pop(), None
    if not any("$" in s for s in (*printed, *quotes)):
        return None, None
    dollars = {
        code
        for code, pat in _DOLLAR_SIGNALS.items()
        if re.search(pat, text) and not (code == "USD" and re.search(r"\b(?:CAD|AUD|NZD|SGD|HKD)\b", text))
    }
    if len(dollars) == 1:
        return dollars.pop(), None
    return None, Flag(
        "AMBIGUOUS_CURRENCY", "medium", "'$' is printed, but not which dollar it is", ("currency",)
    )


# Address forms are as good as a code: a US state with a ZIP, a Canadian or Australian postcode.
_US_STATES = (
    "AL|AK|AZ|AR|CA|CO|CT|DE|DC|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|"
    "NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY"
)
_DOLLAR_SIGNALS = {
    "USD": rf"\bUSD\b|\bUS\$|\b(?:{_US_STATES})\.?,?\s+\d{{5}}(?:-\d{{4}})?\b",
    "CAD": r"\bCAD\b|\bC\$|\b(?:GST/)?HST\b"
    r"|\b(?:AB|BC|MB|NB|NL|NS|ON|PE|QC|SK)\.?,?\s+[A-Z]\d[A-Z]\s?\d[A-Z]\d\b",
    "AUD": r"\bAUD\b|\bA\$|\bABN\b|\b(?:NSW|VIC|QLD|TAS)\s+\d{4}\b",
    "NZD": r"\bNZD\b|\bNZ\$",
    "SGD": r"\bSGD\b|\bS\$",
    "HKD": r"\bHKD\b|\bHK\$",
}


def _line_items(ext: Extraction, currency: str | None) -> list[dict[str, Any]]:
    out = []
    for n, row in enumerate(ext.line_items, 1):
        qty, price, amount = (parse_amount(row.get(k)) for k in ("quantity", "unit_price", "amount"))
        out.append(
            {
                "row_no": n,
                "description": row.get("description"),
                "quantity": f"{qty:f}" if qty is not None else None,
                "unit_price": _money(price, currency) if price is not None else None,
                "amount": _money(amount, currency) if amount is not None else None,
                "raw": dict(row),
            }
        )
    return out


def _rules(
    doc_type: str,
    fields: dict[str, ValidatedField],
    amounts: dict[str, Decimal],
    items: list[dict[str, Any]],
    ir: dict[str, Any],
) -> list[Flag]:
    flags: list[Flag] = []
    for name in REQUIRED[doc_type]:
        if name in fields and fields[name].status == "not_found":
            flags.append(Flag("MISSING_FIELD", "medium", f"{name} was not found", (name,)))

    def evidence(*names: str) -> list[dict[str, Any]]:
        return [e for n in names if n in fields for e in fields[n].evidence]

    subtotal, tax, total = (amounts.get(k) for k in ("subtotal", "tax_total", "total_amount"))
    # An unreadable amount makes the sum meaningless, so it is not compared.
    rows = [Decimal(i["amount"]["amount"]) for i in items if i["amount"]]
    if len(rows) == len(items) and (r := lines_match_subtotal(rows, subtotal, total, tax)) and not r[0]:
        against = "subtotal" if subtotal is not None else "total_amount"
        msg = f"line items sum to {r[1]:f} but the {against.replace('_amount', '')} is {r[2]:f}"
        flags.append(Flag("LINE_ITEMS_MISMATCH", "medium", msg, (against,), evidence(against)))
    if (t := total_adds_up(subtotal, tax, total)) and not t[0] and not _less_commission(amounts, ir):
        names = ("subtotal", "tax_total", "total_amount")
        msg = f"subtotal plus tax is {t[1]:f} but the total is {total:f}"
        flags.append(Flag("TOTAL_MISMATCH", "high", msg, names, evidence(*names)))
    bad = [
        i["row_no"]
        for i in items
        if i["quantity"]
        and i["unit_price"]
        and i["amount"]
        and abs(Decimal(i["quantity"]) * Decimal(i["unit_price"]["amount"]) - Decimal(i["amount"]["amount"]))
        > tolerance(Decimal(i["amount"]["amount"]))
    ]
    if bad:
        shown = ", ".join(map(str, bad[:10]))
        flags.append(
            Flag(
                "LINE_AMOUNT_MISMATCH", "low", f"quantity times price differs from the amount in row {shown}"
            )
        )

    issued, due = (fields[n].value if n in fields else None for n in ("invoice_date", "due_date"))
    if issued and due and due < issued:
        dates = ("invoice_date", "due_date")
        flags.append(
            Flag("DUE_BEFORE_ISSUE", "medium", f"due {due}, issued {issued}", dates, evidence(*dates))
        )
    if total is not None and total < 0 and not _is_credit_note(ir):
        flags.append(
            Flag(
                "NEGATIVE_TOTAL",
                "high",
                "the total is negative but this is not marked as a credit note",
                ("total_amount",),
                evidence("total_amount"),
            )
        )
    return flags


def _less_commission(amounts: dict[str, Decimal], ir: dict[str, Any]) -> bool:
    """Gross 1,000 less the agency's 150 is 850, plus 34 tax is 884 to pay: tax is not added to the gross.

    The commission must be printed with that amount, or a wrong total would pass as one.
    """
    if len(amounts.keys() & set(MONEY)) < len(MONEY):
        return False
    subtotal, tax, total, due = (amounts[k] for k in MONEY)
    kept, text = total - subtotal, _text(ir)
    return (
        kept > 0
        and subtotal + tax == due
        and bool(re.search(r"\bagency comm", text, re.I))
        and bool(re.search(rf"(?<![\d.,]){kept:,.2f}(?!\d)|(?<![\d.,]){kept:.2f}(?!\d)", text))
    )


def _is_credit_note(ir: dict[str, Any]) -> bool:
    return bool(re.search(r"\b(credit (?:note|memo)|refund|gutschrift|avoir)\b", _text(ir), re.I))
