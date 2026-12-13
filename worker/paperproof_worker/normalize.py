"""Deterministic normalizers for raw extracted values (ADR-0011). No LLM, no floats."""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation

MONTHS = {
    m: i + 1
    for i, names in enumerate(
        (
            "january jan januar janvier januari enero ene janv",
            "february feb februar fevrier februari febrero fevr",
            "march mar marz mars maart marzo mrz mrt",
            "april apr avril abril avr abr",
            "may mai mei mayo",
            "june jun juni juin junio",
            "july jul juli juillet julio juil",
            "august aug aout augustus agosto ago",
            "september sep sept septembre septiembre",
            "october oct oktober okt octobre octubre",
            "november nov novembre noviembre",
            "december dec dezember dez decembre diciembre dic",
        )
    )
    for m in names.split()
}
SYMBOLS = {
    "€": "EUR",
    "£": "GBP",
    "¥": "JPY",
    "₹": "INR",
    "RM": "MYR",
    "Rp": "IDR",
    "A$": "AUD",
    "C$": "CAD",
    "CA$": "CAD",
    "US$": "USD",
    "NZ$": "NZD",
}
CODES = frozenset(
    [
        "USD",
        "EUR",
        "GBP",
        "CAD",
        "AUD",
        "NZD",
        "CHF",
        "JPY",
        "CNY",
        "INR",
        "MYR",
        "IDR",
        "SGD",
        "HKD",
        "SEK",
        "NOK",
        "DKK",
        "PLN",
        "MXN",
        "BRL",
        "ZAR",
        "AED",
    ]
)
_AMOUNT = re.compile(r"\d(?:[\d.,'’\s]*\d)?")

_DAY_MONTH = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th|er|\.)?[\s\-/]*(?:day of |de )?"
    r"([a-z]{3,10})\.?[\s,\-/]*(?:de )?(\d{4}|\d{2})\b"
)
_MONTH_DAY = re.compile(r"\b([a-z]{3,10})\.?[\s\-]*(\d{1,2})(?:st|nd|rd|th)?[\s,.\-]+(\d{4}|\d{2})\b")


def fold(s: str) -> str:
    """Lower-case, strip accents, collapse whitespace."""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s).strip().casefold()


def parse_amount(raw: str | None) -> Decimal | None:
    """'1,234.56', '1.234,56 €', '(12.00)', 'RM9', '60.000' -> Decimal. None if not one number."""
    if not raw:
        return None
    s = unicodedata.normalize("NFKC", raw).strip()
    found = _AMOUNT.findall(s)
    if len(found) != 1:
        return None
    num = re.sub(r"[\s'’]", "", found[0])
    start = s.index(found[0])
    negative = (
        bool(re.search(r"[-−–]\s*[^\d\s]{0,3}\s*$", s[:start]))
        or bool(re.match(r"\s*(-|CR\b)", s[start + len(found[0]) :]))
        or (s.startswith("(") and s.endswith(")"))
    )
    dot, comma = num.rfind("."), num.rfind(",")
    sep = None
    if dot >= 0 and comma >= 0:
        sep = "." if dot > comma else ","
    elif dot >= 0 or comma >= 0:
        c = "." if dot >= 0 else ","
        # One separator followed by exactly three digits is a thousands group ("60.000").
        if num.count(c) == 1 and len(num.rsplit(c, 1)[1]) != 3:
            sep = c
        elif num.count(c) > 1 and len(num.rsplit(c, 1)[1]) in (1, 2):
            sep = c  # "4.917.45": OCR read the comma as a full stop; a group never has two digits
    if sep:
        whole, frac = num.rsplit(sep, 1)
        num = f"{re.sub(r'[.,]', '', whole) or '0'}.{frac}"
    else:
        num = re.sub(r"[.,]", "", num)
    try:
        d = Decimal(num)
    except InvalidOperation:
        return None
    return -d if negative else d


def amount_str(d: Decimal) -> str:
    return f"{d:f}"


def parse_currency(raw: str | None) -> str | None:
    """ISO code from a code or an unambiguous symbol. A bare '$' stays None (ADR-0011)."""
    if not raw:
        return None
    for tok in re.findall(r"(?<![A-Za-z])[A-Z]{3}(?![A-Za-z])", raw):
        if tok in CODES:
            return str(tok)
    for sym in sorted(SYMBOLS, key=len, reverse=True):
        # "CA$" is not "A$", and "FORM" is not "RM".
        if re.search(rf"(?<![A-Za-z]){re.escape(sym)}", raw):
            return SYMBOLS[sym]
    return None


def _iso(y: int, m: int, d: int) -> str | None:
    if y < 100:
        y += 2000 if y < 70 else 1900
    try:
        out = date(y, m, d)
    except ValueError:
        return None
    return out.isoformat() if 1950 <= out.year <= 2100 else None


def parse_date(raw: str | None, dayfirst: bool | None = None) -> tuple[str | None, bool]:
    """(ISO date, ambiguous). A numeric date that could be either order is ambiguous unless
    `dayfirst` says which; it is then returned month-first, and the caller decides."""
    if not raw:
        return None, False
    s = re.sub(r"(\d) (?=(?:st|nd|rd|th)\b)", r"\1", fold(raw))  # "1 st day of May"
    if m := re.search(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b", s):
        return _iso(int(m[1]), int(m[2]), int(m[3])), False
    if (m := _DAY_MONTH.search(s)) and m[2] in MONTHS:
        return _iso(int(m[3]), MONTHS[m[2]], int(m[1])), False
    if (m := _MONTH_DAY.search(s)) and m[1] in MONTHS:
        return _iso(int(m[3]), MONTHS[m[1]], int(m[2])), False
    if m := re.search(r"\b(\d{1,2})\s?[-/.]\s?(\d{1,2})\s?[-/.]\s?(\d{4}|\d{2})\b", s):
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        if a > 12:
            return _iso(y, b, a), False
        if b > 12 or a == b:
            return _iso(y, a, b), False
        if dayfirst is None:
            return _iso(y, a, b), True
        return (_iso(y, b, a) if dayfirst else _iso(y, a, b)), False
    return None, False


NUMBER_WORDS = {
    w: n
    for n, w in enumerate(
        [
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
        ],
        1,
    )
} | {
    w: 10 * n
    for n, w in enumerate(["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"], 2)
}
DAYS_PER = {"day": 1, "month": 30, "year": 365}


def parse_number(raw: str) -> int | None:
    """'60', 'sixty', 'twenty-four'. With both, 'sixty (60)', the digits decide."""
    s = fold(raw)
    if m := re.search(r"\d+", s):
        return int(m[0])
    words = [NUMBER_WORDS[w] for w in re.findall(r"[a-z]+", s) if w in NUMBER_WORDS]
    if len(words) == 2 and words[0] >= 20 > 10 > words[1]:
        return sum(words)
    return words[0] if words else None


def parse_duration(raw: str) -> tuple[int, str] | None:
    """'sixty (60) days' -> (60, 'day')."""
    m = re.search(r"(.*?)\b(day|month|year)s?\b", fold(raw))
    n = parse_number(m[1]) if m else None
    return (n, m[2]) if m and n is not None else None


def infer_dayfirst(text: str) -> bool | None:
    """Day-first or month-first for a document's numeric dates, from the document itself.

    Unambiguous dates in the same document decide, then its currency or the issuer's country.
    None if nothing does.
    """
    votes = {True: 0, False: 0}
    for m in re.finditer(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](?:\d{4}|\d{2})\b", text):
        a, b = int(m[1]), int(m[2])
        if a > 12 >= b:
            votes[True] += 1
        elif b > 12 >= a:
            votes[False] += 1
    if votes[True] != votes[False]:
        return votes[True] > votes[False]
    if re.search(
        r"[€£]|\b(?:A|NZ)\$|\b(?:EUR|GBP|MYR|AUD|IDR|INR|SDN\.? BHD|BHD)\b|\bRM\s?\d|\bRp\.?\s?\d", text
    ):
        return True
    if re.search(r"\bUSD\b|\b[A-Z]{2}\s+\d{5}(?:-\d{4})?\b", text):
        return False
    return None
