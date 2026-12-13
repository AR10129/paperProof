"""Signals for "is this field right?" (PIPELINE_CONTRACTS §8, ADR-0009).

Every signal is measured from the document or from a check. What a model says about its own
confidence is not used: it is poorly calibrated, and text in the document can change it.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from paperproof_worker.extract.clauses import MIN_CHARS, grams, models, sentences
from paperproof_worker.extract.rules import LABELS
from paperproof_worker.validate.ground import value_in_quote
from paperproof_worker.validate.rules import lines_match_subtotal, tolerance

FEATURES_VERSION = "features.v2"
MONEY = frozenset({"subtotal", "tax_total", "total_amount", "amount_due"})
# A flag with one of these codes says that the named field is probably wrong, so a person looks at
# it whatever its confidence. The other flags are about the deal, not about our reading of it.
FAILED_CHECKS = frozenset(
    {
        "AMBIGUOUS_CURRENCY",
        "AMBIGUOUS_DATE",
        "AMENDED_SECTION",
        "DUE_BEFORE_ISSUE",
        "ENDS_BEFORE_START",
        "LINE_ITEMS_MISMATCH",
        "MISSING_FIELD",
        "NEGATIVE_TOTAL",
        "TOTAL_MISMATCH",
        "UNGROUNDED",
        "UNREADABLE_VALUE",
    }
)
VALUE_FEATURES = (
    "ocr_min",
    "ocr_mean",
    "scanned",
    "grounding",
    "flagged",
    "repeated",
    "adds_up",
    "parts",
    "length",
    "digits",
    "filled",
    "long_doc",
    "clause",
)
ABSENT_FEATURES = ("ocr_doc", "scanned", "filled", "long_doc", "hint")


@dataclass(frozen=True)
class FeatureRow:
    field: str
    kind: str  # value | absent: "it says X" and "it says nothing" fail in different ways
    features: dict[str, float]
    failed: tuple[str, ...]  # codes in FAILED_CHECKS that name this field


def _amount(f: dict[str, Any] | None) -> Decimal | None:
    v = f["value"] if f else None
    try:
        return Decimal(v["amount"]) if isinstance(v, dict) else None
    except InvalidOperation:
        return None


def _adds_up(fields: dict[str, Any], items: list[dict[str, Any]]) -> set[str]:
    """Amounts that a sum on the document confirms. A wrong reading rarely adds up."""
    sub, tax, total, due = (
        _amount(fields.get(n)) for n in ("subtotal", "tax_total", "total_amount", "amount_due")
    )
    good: set[str] = set()
    if sub is not None and tax is not None and total is not None:
        if abs(sub + tax - total) <= tolerance(total):
            good |= {"subtotal", "tax_total", "total_amount"}
        elif sub == total:  # tax inside the price: the sum says nothing about the tax
            good |= {"subtotal", "total_amount"}
    if (rows := row_amounts(items)) and (r := lines_match_subtotal(rows, sub, total, tax)) and r[0]:
        good |= {"subtotal"} if sub is not None else {"total_amount"}
    if due is not None and due == total and "total_amount" in good:
        good.add("amount_due")
    return good


def row_amounts(items: list[dict[str, Any]]) -> list[Decimal]:
    """Amounts of all line items; empty if one is unreadable, because then the sum says nothing."""
    rows = [Decimal(i["amount"]["amount"]) for i in items if i["amount"]]
    return rows if len(rows) == len(items) else []


def items_confirmed(fields: dict[str, Any], items: list[dict[str, Any]]) -> bool:
    """Line items have no confidence of their own: they are trusted only if they sum to the subtotal."""
    sub, tax, total = (_amount(fields.get(n)) for n in ("subtotal", "tax_total", "total_amount"))
    r = lines_match_subtotal(row_amounts(items), sub, total, tax)
    return bool(r and r[0])


def _span_confidence(evidence: list[dict[str, Any]], blocks: dict[str, dict[str, Any]]) -> list[float]:
    """OCR confidence of the words under the evidence boxes. Printed text (no OCR) is certain."""
    out: list[float] = []
    for e in evidence:
        b = blocks.get(e["block_id"])
        if not b:
            continue
        box = e["bbox"]
        conf = [
            s["conf"]
            for s in b.get("spans") or []
            if s["conf"] is not None and box and _inside(s["bbox"], box)
        ]
        if not conf and b.get("ocr_confidence") is not None:
            conf = [b["ocr_confidence"]]
        out += [float(c) for c in conf] or [1.0]
    return out


def _inside(a: list[float], b: list[float]) -> bool:
    x, y = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2
    return b[0] - 1 <= x <= b[2] + 1 and b[1] - 1 <= y <= b[3] + 1


def _elsewhere(
    name: str, raw: Any, evidence: list[dict[str, Any]], blocks: dict[str, dict[str, Any]]
) -> bool:
    """Is the value printed a second time, outside its evidence?"""
    if not isinstance(raw, str) or len(raw) > 200:
        return False
    used = {e["block_id"] for e in evidence}
    return any(value_in_quote(name, raw, str(b["text"])) for k, b in blocks.items() if k not in used)


def _logit(p: float) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def clause_margins(blocks: list[dict[str, Any]]) -> dict[str, float]:
    """Per clause, how far the best sentence is above (+) or below (-) what counts as found."""
    best = dict.fromkeys(models(), 0.0)
    for s in sentences(blocks):
        if len(s.text) >= MIN_CHARS:
            g = grams(s.text)
            for name, m in models().items():
                best[name] = max(best[name], m.probability(g))
    return {name: _logit(p) - _logit(models()[name].threshold) for name, p in best.items()}


def printed_labels(doc_type: str, blocks: list[dict[str, Any]]) -> set[str]:
    """Fields whose label is printed somewhere. "Due date" on the page and no date found is a bad sign."""
    text = "\n".join(str(b["text"]) for b in blocks)
    return {
        name
        for name, patterns in LABELS.get(doc_type, {}).items()
        if any(re.search(rf"(?<!\w)(?:{p})(?!\w)", text, re.I) for p in patterns)
    }


def field_features(doc_type: str, result: dict[str, Any], ir: dict[str, Any]) -> list[FeatureRow]:
    """`result` is the validate output of one document, `ir` its pages."""
    fields: dict[str, Any] = result["fields"]
    if not fields:
        return []
    blocks = {b["block_id"]: b for b in ir["blocks"]}
    pages = {p["page_no"]: p for p in ir["pages"]}
    failed: dict[str, set[str]] = {}
    for fl in result["flags"]:
        if fl["code"] in FAILED_CHECKS:
            for n in fl["fields"]:
                failed.setdefault(n, set()).add(fl["code"])
    adds_up = _adds_up(fields, result["line_items"])
    ocr = [float(b["ocr_confidence"]) for b in ir["blocks"] if b.get("ocr_confidence") is not None]
    ocr_doc = sum(ocr) / len(ocr) if ocr else 1.0
    n_scanned = sum(p["page_kind"] != "native_text" for p in ir["pages"])
    scanned = n_scanned / len(ir["pages"]) if ir["pages"] else 0.0
    filled = sum(f["status"] != "not_found" for f in fields.values()) / len(fields)
    long_doc = math.log10(max(1, len(ir["pages"])))
    margins = clause_margins(ir["blocks"]) if doc_type == "contract" else {}
    printed = printed_labels(doc_type, ir["blocks"])

    out = []
    for name, f in fields.items():
        codes = tuple(sorted(failed.get(name, ())))
        if f["status"] == "not_found":
            row = {
                "ocr_doc": ocr_doc,
                "scanned": scanned,
                "filled": filled,
                "long_doc": long_doc,
                # 1: the label is printed, or a sentence is as likely as one that counts. 0: no trace.
                "hint": math.exp(min(0.0, margins[name])) if name in margins else float(name in printed),
            }
            out.append(FeatureRow(name, "absent", row, codes))
            continue
        ev = f["evidence"]
        conf = _span_confidence(ev, blocks) or [0.0]
        text = (
            "; ".join(map(str, f["raw_value"])) if isinstance(f["raw_value"], list) else str(f["raw_value"])
        )
        page = pages.get(ev[0]["page"]) if ev else None
        row = {
            "ocr_min": min(conf),
            "ocr_mean": sum(conf) / len(conf),
            "scanned": float(bool(page) and page["page_kind"] != "native_text"),  # type: ignore[index]
            "grounding": min((e["grounding_score"] for e in ev), default=0.0) / 100,
            "flagged": float(bool(codes)),
            "repeated": float(_elsewhere(name, f["raw_value"], ev, blocks)),
            "adds_up": float(name in adds_up),
            "parts": math.log1p(max(0, len(ev) - 1)),
            "length": math.log1p(len(text)),
            "digits": len(re.findall(r"\d", text)) / max(1, len(text)),
            "filled": filled,
            "long_doc": long_doc,
            "clause": min(6.0, max(0.0, margins.get(name, 0.0))),
        }
        out.append(FeatureRow(name, "value", row, codes))
    return out
