"""Deterministic auto-verification of pre-labels (spec §5.3 ground truth step 2).

Per field: the evidence quote must exist in the pipeline IR text of the cited page (fuzzy,
OCR-tolerant), the value must appear in its quote, dates must parse; per document: invoice
arithmetic must hold. Failures, and disagreement between two labelers, mark fields `disputed`
so the owner reviews them first. Nothing here makes a label count: only owner verification does.
"""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any

from rapidfuzz import fuzz

from ppdata.datasets.convert_util import decimal_amount, iso_date
from ppdata.prelabel.base import DATE_FIELDS, MONEY_FIELDS

QUOTE_MIN_SCORE = 90.0
TOLERANCE = Decimal("0.01")


def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).lower()
    return re.sub(r"\s+", " ", s).strip()


def quote_in_page(quote: str, page_text: str) -> float:
    q, t = norm_text(quote), norm_text(page_text)
    if not q or not t:
        return 0.0
    if q in t:
        return 100.0
    return float(fuzz.partial_ratio(q, t))


def value_in_quote(name: str, value: str, quote: str) -> bool:
    if name in MONEY_FIELDS:
        v = decimal_amount(value)
        return v is not None and any(decimal_amount(m) == v for m in re.findall(r"-?[\d][\d.,\s]*", quote))
    return (
        norm_text(value) in norm_text(quote) or fuzz.partial_ratio(norm_text(value), norm_text(quote)) >= 90
    )


def comparable(name: str, value: str) -> str:
    """A value's canonical form for labeler agreement: amounts and dates by meaning, text normalised."""
    if name in MONEY_FIELDS and (a := _dec(value)) is not None:
        return f"money:{a.normalize()}"
    if name in DATE_FIELDS and (d := iso_date(value, dayfirst=False)) is not None:
        return f"date:{d}"
    return norm_text(value)


def _dec(v: str | None) -> Decimal | None:
    a = decimal_amount(v)
    try:
        return Decimal(a) if a is not None else None
    except InvalidOperation:
        return None


def arithmetic_problems(fields: dict[str, str], line_amounts: list[str]) -> list[tuple[str, str]]:
    """[(field, reason)] for invoice sums that do not add up (±0.01)."""
    probs: list[tuple[str, str]] = []
    sub, tax, tot = (
        _dec(fields.get("subtotal")),
        _dec(fields.get("tax_total")),
        _dec(fields.get("total_amount")),
    )
    if sub is not None and tot is not None and abs(sub + (tax or Decimal(0)) - tot) > TOLERANCE:
        probs.append(("total_amount", f"subtotal {sub} + tax {tax or 0} != total {tot}"))
    lines = [d for d in (_dec(a) for a in line_amounts) if d is not None]
    if lines and len(lines) == len(line_amounts):
        target_name, target = (
            ("subtotal", sub) if sub is not None else ("total_amount", tot if tax is None else None)
        )
        if target is not None and abs(sum(lines, Decimal(0)) - target) > TOLERANCE:
            probs.append((target_name, f"line items sum {sum(lines, Decimal(0))} != {target_name} {target}"))
    return probs


def auto_verify(
    label: dict[str, Any], page_texts: list[str], second: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Annotate each field in a stored label with `status` (auto_ok | disputed) and `reasons`."""
    by_name: dict[str, str] = {}
    for f in label["fields"]:
        reasons: list[str] = []
        page = f.get("page")
        text = (
            page_texts[page - 1]
            if isinstance(page, int) and 1 <= page <= len(page_texts)
            else "\n".join(page_texts)
        )
        score = quote_in_page(f.get("quote", ""), text)
        if score < QUOTE_MIN_SCORE:
            whole = quote_in_page(f.get("quote", ""), "\n".join(page_texts))
            reasons.append(
                f"quote not found on page {page} (score {score:.0f})"
                if whole < QUOTE_MIN_SCORE
                else f"quote found, but not on cited page {page}"
            )
        if not value_in_quote(f["name"], f.get("value", ""), f.get("quote", "")):
            reasons.append("value not in its quote")
        if f["name"] in DATE_FIELDS and iso_date(f.get("value"), dayfirst=False) is None:
            reasons.append("date does not parse")
        if f["name"] in MONEY_FIELDS and decimal_amount(f.get("value")) is None:
            reasons.append("amount does not parse")
        f["quote_score"] = round(score, 1)
        f["reasons"] = reasons
        by_name.setdefault(f["name"], f.get("value", ""))
    for name, why in arithmetic_problems(
        by_name, [li.get("amount", "") for li in label.get("line_items", [])]
    ):
        for f in label["fields"]:
            if f["name"] == name:
                f["reasons"].append(why)
    if second is not None:
        other: dict[str, set[str]] = {}
        for f in second["fields"]:
            other.setdefault(f["name"], set()).add(comparable(f["name"], f.get("value", "")))
        for f in label["fields"]:
            if f["name"] in other and comparable(f["name"], f.get("value", "")) not in other[f["name"]]:
                f["reasons"].append("second labeler disagrees")
    for f in label["fields"]:
        f["status"] = "disputed" if f["reasons"] else "auto_ok"
    label["auto_verify"] = {
        "disputed": sum(f["status"] == "disputed" for f in label["fields"]),
        "fields": len(label["fields"]),
    }
    return label
