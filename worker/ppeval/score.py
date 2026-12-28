"""Per-field scoring (EVAL_PLAN.md §3).

Ground truth is not equally complete everywhere: Deepform labels only the advertiser and the
gross amount, so an invoice date found there is neither right nor wrong. SCORED lists, per
source, the fields its annotators covered. Only those count, and only for those does
"absent from the labels" mean "absent from the document".
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import numpy as np
from rapidfuzz import fuzz
from rapidfuzz.distance import Levenshtein

from paperproof_worker.extract.clauses import CLAUSES
from paperproof_worker.extract.types import Extraction
from paperproof_worker.normalize import (
    DAYS_PER,
    fold,
    parse_amount,
    parse_currency,
    parse_date,
    parse_duration,
)

SCORED: dict[str, frozenset[str]] = {
    "cord": frozenset({"subtotal", "tax_total", "total_amount", "line_items"}),
    "sroie": frozenset({"merchant_name", "merchant_address", "date", "total_amount"}),
    # Currency is assumed by the converter (all USD), not annotated.
    "deepform": frozenset({"advertiser_name", "total_amount"}),
    "cuad": frozenset(
        {"title", "parties", "governing_law", "effective_date", "expiration_date", "renewal_notice_days"}
    ),
    "kleister_nda": frozenset({"parties", "effective_date", "governing_law", "term"}),
    "synthetic": frozenset(
        {
            "invoice_number",
            "po_number",
            "invoice_date",
            "due_date",
            "vendor_name",
            "vendor_address",
            "vendor_tax_id",
            "customer_name",
            "customer_address",
            "currency",
            "subtotal",
            "tax_total",
            "total_amount",
            "amount_due",
            "payment_terms",
            "line_items",
        }
    ),
}
MONEY = frozenset({"subtotal", "tax_total", "total_amount", "amount_due"})
DATES = frozenset({"invoice_date", "due_date", "date", "effective_date", "expiration_date"})
IDS = frozenset({"invoice_number", "po_number", "vendor_tax_id"})
AMOUNT_TOLERANCE = Decimal("0.01")
TEXT_TOLERANT = 0.9  # OCR-level differences in names and addresses
TEXT_PARTIAL = 0.5
CLAUSE_OVERLAP = 80.0  # partial_ratio: the shorter text is, but for OCR and line breaks, in the longer
CORRECT = frozenset({"exact", "tolerant"})


@dataclass
class FieldScore:
    field: str
    expected: Any
    predicted: Any
    match: str  # exact | tolerant | partial | wrong | miss | hallucinated | correct_not_found
    score: float  # ANLS for text, 0/1 otherwise
    tp: int
    fp: int
    fn: int
    raw: Any = None
    quote: str | None = None


def text_key(s: str) -> str:
    return re.sub(r"[^\w]+", " ", fold(s).replace("&", " and ")).strip()


_LEGAL_FORM = {"incorporated": "inc", "corporation": "corp", "limited": "ltd", "company": "co"}


def party_key(s: str) -> str:
    """Kleister writes "Escalade Inc." where the contract prints "Escalade, Incorporated"."""
    words = [_LEGAL_FORM.get(w, w) for w in text_key(s).split()]
    return " ".join(words[1:] if words[:1] == ["the"] else words)


def similarity(a: str, b: str) -> float:
    x, y = text_key(a), text_key(b)
    return float(Levenshtein.normalized_similarity(x, y)) if x or y else 1.0


def months(term: str) -> int | None:
    m = re.search(r"(\d+)\s*(year|month)", fold(term))
    return int(m[1]) * (12 if m[2] == "year" else 1) if m else None


def canonical(name: str, raw: str | None, dayfirst: bool | None) -> str | None:
    """The normalized value a raw string stands for; None if it is empty or does not parse."""
    if raw is None or not raw.strip():
        return None
    if name in MONEY:
        d = parse_amount(raw)
        return f"{d:f}" if d is not None else None
    if name in DATES:
        return parse_date(raw, dayfirst)[0]
    if name == "currency":
        return parse_currency(raw)
    if name == "renewal_notice_days":
        n = parse_duration(raw)
        return str(n[0] * DAYS_PER[n[1]]) if n else None
    return re.sub(r"\s+", " ", raw).strip()


def compare(name: str, want: str, got: str) -> tuple[str, float]:
    if name in MONEY:
        a, b = Decimal(want), Decimal(got)
        if a == b:
            return "exact", 1.0
        return ("tolerant", 1.0) if abs(a - b) <= AMOUNT_TOLERANCE else ("wrong", 0.0)
    if name in DATES or name == "currency":
        return ("exact", 1.0) if want == got else ("wrong", 0.0)
    if name in IDS:
        same = re.sub(r"\W", "", fold(want)) == re.sub(r"\W", "", fold(got))
        return ("exact", 1.0) if same else ("wrong", 0.0)
    if name == "term" and (m := months(want)) is not None:
        return ("exact", 1.0) if months(got) == m else ("wrong", 0.0)
    if name == "governing_law":
        # CUAD labels the whole clause, Kleister the place. The place name must be in the clause.
        w, g = text_key(want), re.sub(r"^(the )?(state|commonwealth|province) of ", "", text_key(got))
        inside = len(w) > 40 and bool(g) and re.search(rf"\b{re.escape(g)}\b", w) is not None
        return ("exact", 1.0) if w == g or inside else ("wrong", 0.0)
    s = similarity(want, got)
    if s == 1.0:
        return "exact", 1.0
    if s >= TEXT_TOLERANT:
        return "tolerant", s
    # ANLS: similarity under one half counts as zero.
    return ("partial", s) if s >= TEXT_PARTIAL else ("wrong", 0.0)


def assign(gain: np.ndarray) -> list[tuple[int, int]]:
    """Maximum-gain one-to-one assignment (Hungarian algorithm, O(n^3))."""
    if 0 in gain.shape:
        return []
    transposed = gain.shape[0] > gain.shape[1]
    cost = -(gain.T if transposed else gain)
    n, m = cost.shape
    u, v = np.zeros(n + 1), np.zeros(m + 1)
    match = np.zeros(m + 1, dtype=int)
    for i in range(1, n + 1):
        match[0] = i
        j0 = 0
        best = np.full(m + 1, np.inf)
        prev = np.zeros(m + 1, dtype=int)
        used = np.zeros(m + 1, dtype=bool)
        while True:
            used[j0] = True
            i0, delta, j1 = match[j0], np.inf, 0
            for j in range(1, m + 1):
                if used[j]:
                    continue
                cur = cost[i0 - 1, j - 1] - u[i0] - v[j]
                if cur < best[j]:
                    best[j], prev[j] = cur, j0
                if best[j] < delta:
                    delta, j1 = best[j], j
            for j in range(m + 1):
                if used[j]:
                    u[match[j]] += delta
                    v[j] -= delta
                else:
                    best[j] -= delta
            j0 = j1
            if match[j0] == 0:
                break
        while j0:
            match[j0] = match[prev[j0]]
            j0 = prev[j0]
    pairs = [(int(match[j]) - 1, j - 1) for j in range(1, m + 1) if match[j]]
    return sorted((b, a) if transposed else (a, b) for a, b in pairs)


def _score_list(name: str, want: list[str], got: list[str]) -> FieldScore:
    gain = np.array([[similarity(party_key(w), party_key(g)) for g in got] for w in want]).reshape(
        len(want), len(got)
    )
    good = [(i, j) for i, j in assign(gain) if gain[i, j] >= TEXT_TOLERANT]
    tp = len(good)
    if not want:
        match = "hallucinated" if got else "correct_not_found"
    elif not got:
        match = "miss"
    elif tp == len(want) == len(got):
        match = "exact" if all(gain[i, j] == 1.0 for i, j in good) else "tolerant"
    else:
        match = "partial" if tp else "wrong"
    denom = max(len(want), len(got))
    return FieldScore(name, want, got, match, tp / denom if denom else 1.0, tp, len(got) - tp, len(want) - tp)


def score_field(name: str, want: str | None, got: str | None, unreadable: str | None = None) -> FieldScore:
    """`unreadable`: what the extractor reported when it does not parse. It still made a claim."""
    if got is None and unreadable is not None:
        if want is None:
            return FieldScore(name, None, unreadable, "hallucinated", 0.0, 0, 1, 0)
        return FieldScore(name, want, unreadable, "wrong", 0.0, 0, 1, 1)
    if want is None:
        if got is None:
            return FieldScore(name, None, None, "correct_not_found", 1.0, 0, 0, 0)
        return FieldScore(name, None, got, "hallucinated", 0.0, 0, 1, 0)
    if got is None:
        return FieldScore(name, want, None, "miss", 0.0, 0, 0, 1)
    match, s = compare(name, want, got)
    ok = int(match in CORRECT)
    return FieldScore(name, want, got, match, s, ok, 1 - ok, 1 - ok)


_CELLS = ("description", "quantity", "unit_price", "amount")


def _cells(row: dict[str, Any]) -> dict[str, str | Decimal]:
    out: dict[str, str | Decimal] = {}
    for k in _CELLS:
        v = row.get(k)
        if isinstance(v, dict):
            v = v.get("amount")
        if v is None or not str(v).strip():
            continue
        if k == "description":
            out[k] = str(v)
        elif (d := parse_amount(str(v))) is not None:
            out[k] = d
    return out


def _cell_equal(k: str, a: str | Decimal, b: str | Decimal) -> bool:
    if k == "description":
        return similarity(str(a), str(b)) >= TEXT_TOLERANT
    return abs(Decimal(a) - Decimal(b)) <= AMOUNT_TOLERANCE


def score_items(
    want: list[dict[str, Any]], got: list[dict[str, Any]], labelled_columns: bool
) -> dict[str, int]:
    """Rows paired by the assignment with most equal cells. A row is right if every labelled cell is.

    `labelled_columns`: count a predicted cell the labels do not have as wrong only where the
    labels say which columns the document prints (synthetic).
    """
    w, g = [_cells(r) for r in want], [_cells(r) for r in got]
    gain = np.zeros((len(w), len(g)))
    for i, a in enumerate(w):
        for j, b in enumerate(g):
            gain[i, j] = sum(_cell_equal(k, a[k], b[k]) for k in a.keys() & b.keys())
            if "description" in a and "description" in b:  # breaks ties between equal amounts
                gain[i, j] += 0.1 * similarity(str(a["description"]), str(b["description"]))
    rows = cells = 0
    for i, j in assign(gain):
        hit = sum(_cell_equal(k, w[i][k], g[j][k]) for k in w[i].keys() & g[j].keys())
        cells += hit
        rows += int(bool(w[i]) and hit == len(w[i]))
    columns = {k for r in w for k in r}
    return {
        "rows_tp": rows,
        "rows_pred": len(g),
        "rows_gt": len(w),
        "cells_tp": cells,
        "cells_pred": sum(len(r) if labelled_columns else len(r.keys() & columns) for r in g),
        "cells_gt": sum(len(r) for r in w),
    }


def score_clauses(source: str, gt: dict[str, Any], ext: Extraction | None) -> list[FieldScore]:
    """Is there such a clause, and did we quote a sentence the lawyers marked? Both must be right.

    Reported on its own: 18 clause types would drown the other fields in one average.
    """
    out: list[FieldScore] = []
    if source != "cuad":
        return out
    for name, category in CLAUSES.items():
        if name == "renewal_notice_days":  # a value, scored with the fields
            continue
        cand = ext.fields.get(name) if ext else None
        got = str(cand.value) if cand and cand.status != "not_found" and cand.value else None
        want = list(gt["clauses"].get(category) or [])
        shown = " | ".join(want) or None
        if want and got:
            s = max(fuzz.partial_ratio(text_key(w), text_key(got)) for w in want)
            ok = int(s >= CLAUSE_OVERLAP)
            out.append(FieldScore(name, shown, got, "exact" if ok else "wrong", s / 100, ok, 1 - ok, 1 - ok))
        else:
            out.append(score_field(name, shown, got))
    return out


def _unlabelled(gt: dict[str, Any]) -> set[str]:
    """Fields whose label does not parse: a blank to fill in ("[]/[]/2020") is neither present nor absent."""
    raw = {k.removesuffix("_raw"): str(v) for k, v in (gt.get("extra") or {}).items() if k.endswith("_raw")}
    # An agreement without end has no end date, and that is a label.
    return {
        "renewal_notice_days" if k == "renewal_notice" else k
        for k, v in raw.items()
        if "perpetual" not in v.lower()
    }


def score_document(
    source: str, gt: dict[str, Any], ext: Extraction | None, dayfirst: bool | None
) -> tuple[list[FieldScore], dict[str, int] | None]:
    """Score one document. `ext` is None when the pipeline failed: every labelled value is a miss."""
    scored = SCORED[source] - _unlabelled(gt)
    out: list[FieldScore] = []
    for name in sorted(scored - {"line_items"}):
        cand = ext.fields.get(name) if ext else None
        raw = cand.value if cand and cand.status != "not_found" else None
        if name == "parties":
            got = [r for r in raw if r.strip()] if isinstance(raw, list) else []
            fs = _score_list(name, list(gt.get(name) or []), got)
        else:
            w = (gt.get("extra") or {}).get(name) if name == "renewal_notice_days" else gt.get(name)
            w = str(w) if isinstance(w, int) else w
            want = w["amount"] if isinstance(w, dict) else w
            text = raw.strip() if isinstance(raw, str) else ""
            # A bare "$" is a correct reading that names no currency (ADR-0011): an abstention.
            claim = None if not text or (name == "currency" and text == "$") else text
            fs = score_field(name, want, canonical(name, claim, dayfirst), claim)
        fs.raw = raw
        fs.quote = cand.evidence[0].quote if cand and cand.evidence else None
        out.append(fs)
    items = None
    if "line_items" in scored:
        items = score_items(
            gt.get("line_items") or [], list(ext.line_items) if ext else [], source == "synthetic"
        )
    return out, items
