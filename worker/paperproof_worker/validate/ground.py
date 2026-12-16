"""Evidence grounding (ADR-0008): does the quote exist in the block, and the value in the quote?"""

from __future__ import annotations

import re
from typing import Any

from rapidfuzz import fuzz

from paperproof_worker.normalize import NUMBER_WORDS, fold, parse_amount, parse_date, parse_duration

MIN_SCORE = 90.0  # partial_ratio for quotes of at least SHORT characters
SHORT = 12
AMOUNTS = frozenset(
    {"subtotal", "tax_total", "total_amount", "amount_due", "quantity", "unit_price", "amount"}
)
DATES = frozenset({"invoice_date", "due_date", "date", "effective_date", "expiration_date"})
_QUOTES = str.maketrans("\u2018\u2019\u201c\u201d\u201e", '\'\'"""')
_NUMBER = re.compile(r"\d[\d.,'’ ]*\d|\d")


def _key(s: str) -> str:
    # "inter-\nnational" is one word; a hyphen inside a line stays. Tables have " | " between their
    # cells: nobody printed it.
    s = re.sub(r"\s+\|\s+", " ", s)
    return fold(re.sub(r"(?<=\w)[-\u00ad]\s*\n\s*(?=\w)", "", s)).translate(_QUOTES)


def quote_score(quote: str, block_text: str) -> float:
    """0..100. A short quote matches something almost anywhere, so it must be there exactly."""
    q, b = _key(quote), _key(block_text)
    if not q or not b:
        return 0.0
    if q in b:
        return 100.0
    if len(q) < SHORT or len(q) > 1.2 * len(b):
        return 0.0
    # Digits must agree exactly: "1,840.50" and "1,340.50" are 88% alike and different amounts.
    if not set(_digits(q)) <= set(_digits(b)):
        return min(MIN_SCORE - 1, float(fuzz.partial_ratio(q, b)))
    return float(fuzz.partial_ratio(q, b))


def _digits(s: str) -> list[str]:
    return [re.sub(r"\D", "", m) for m in _NUMBER.findall(s)]


def value_in_quote(name: str, raw: str, quote: str) -> bool:
    if name in AMOUNTS:
        want = parse_amount(raw)
        found = [parse_amount(m) for m in _NUMBER.findall(quote)]
        return want is not None and any(a is not None and abs(a) == abs(want) for a in found)
    if name in DATES:
        # Both readings of 03/04/2025 come from the same printed date.
        return any((d := parse_date(raw, o)[0]) and d == parse_date(quote, o)[0] for o in (True, False))
    v, q = _key(raw), _key(quote)
    if name == "term" and (n := re.match(r"\d+", v)):  # "2 years" from "a term of two years"
        words = re.findall(r"[a-z]+", q)
        said = {int(d) for d in re.findall(r"\d+", q)} | {k for w, k in NUMBER_WORDS.items() if w in words}
        return int(n[0]) in said or parse_duration(q) == parse_duration(v)
    return bool(v) and (v in q or (len(v) >= SHORT and fuzz.partial_ratio(v, q) >= MIN_SCORE))


def score_evidence(quote: str, block: dict[str, Any] | None) -> float:
    """A block id that does not exist grounds nothing."""
    return quote_score(quote, str(block["text"])) if block else 0.0
