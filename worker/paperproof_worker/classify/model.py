"""A logistic model over a few dozen readable features of one page's text.

Features are keywords and text shape, not a learned vocabulary: the training documents come from
few sources, and a vocabulary would learn the sources (Indonesian cafés, NDA boilerplate)
instead of the document types. Weights are fitted by `python -m ppeval classifier`.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

LABELS = ("invoice", "receipt", "contract", "other")
CLASSIFIER_VERSION = "pages.v2"  # v2: same weights, contracts are not cut at pages that look different
WEIGHTS = Path(__file__).with_name("pages.v1.json")

KEYWORDS: dict[str, str] = {
    "invoice": r"\binvoice|rechnung|\bfactu(?:re|ra|ur)\b",
    "invoice_no": r"\b(?:invoice|bill)\s*(?:no|nr|num|number|#)|rechnungs-?\s?n",
    "credit_note": r"\bcredit (?:note|memo)",
    "bill_to": r"\b(?:bill(?:ed)?|sold|invoice|ship|deliver(?:ed)?) to\b|rechnung an",
    "due": r"\b(?:due date|payment due|amount due|balance due|payment terms|net \d\d)\b|f[aä]llig",
    "purchase_order": r"\bpurchase order|\bp\.?o\.? (?:no|number|#)",
    "unit_price": r"\bunit (?:price|cost)|\bqty\b|\bquantity\b",
    "bank": r"\biban\b|\bswift\b|\bsort code\b|\bremit|\bbank (?:account|transfer|details)",
    "advertising": r"\badvertiser|\bspots?\b|\bflight dates?\b|\bagency commission|\bgross amount",
    "order": r"\border\b|\bcontract (?:no|number|#|dates?)",
    "subtotal": r"\bsub\s?-?\s?total",
    "total": r"\b(?:grand |net )?total\b",
    "tax": r"\b(?:tax|gst|vat|pb1|ppn|mwst|tva)\b",
    "cash": r"\bcash\b|\btunai\b|\bchange\b|\bkembali",
    "card": r"\b(?:visa|mastercard|debit card|credit card|approval code)\b",
    "cashier": r"\bcashier|\bkasir|\btable\b|\bpax\b|\bcovers?\b|\bpos\b|\bserver\b",
    "receipt": r"\breceipt\b|\bstruk\b|\bthank you\b|\bplease come again|\bterima kasih",
    "returned": r"\bgoods sold|\bnot (?:returnable|refundable)|\bexchange(?:able)?\b",
    "sdn_bhd": r"\bsdn\b|\bbhd\b",
    "agreement": r"\bagreement\b",
    "party": r"\bpart(?:y|ies)\b",
    "shall": r"\bshall\b",
    "hereto": r"\bhere(?:to|by|in|under|of|after)\b|\bthere(?:of|in|under)\b|\bwhereas\b",
    "confidential": r"\bconfidential",
    "governing": r"\bgoverning law|\bgoverned by|\bjurisdiction\b|\barbitration\b",
    "terminate": r"\bterminat(?:e|ion|ed)\b",
    "witness": r"\bin witness whereof|\bexecuted\b|\bname and title\b",
    "liability": r"\bliabilit|\bindemnif|\bwarrant(?:y|ies)\b|\bobligations?\b",
    "section": r"(?m)^\s*(?:section|article)\s+\d|^\s*\d{1,2}\.\d{1,2}\.?\s+[A-Z]",
    "claim": r"\bclaim(?:ant|s)?\b|\bpolicy (?:no|number|holder)|\binsured\b|\bincident\b|\bdate of loss\b",
    "form": r"\bform\b|\bplease (?:print|complete)|\bcheck one\b|\bfor office use\b|\bsignature\b",
    "memo": r"\bfacsimile|\bfax\b.*\bpages?\b|\bmemo(?:randum)?\b|\bsubject:|\b(?:from|to|cc):",
    "report": r"\breport\b|\bproject\b|\bstudy\b|\bsample\b|\btest\b|\bdepartment\b|\bapproved\b",
}
_COMPILED = {k: re.compile(v, re.I) for k, v in KEYWORDS.items()}
_AMOUNT = re.compile(r"\d{1,3}(?:[.,]\d{3})*[.,]\d{2,3}\b")
FEATURES = (*KEYWORDS, "log_words", "digit_share", "amounts_per_word")


@dataclass(frozen=True)
class PageLabel:
    label: str
    confidence: float
    probs: dict[str, float]


def features(text: str) -> list[float]:
    words = len(text.split())
    letters = sum(ch.isalnum() for ch in text)
    # Counts saturate: a tenth "shall" says little more than the third.
    hits = [min(3, sum(1 for _ in p.finditer(text))) / 3 for p in _COMPILED.values()]
    return [
        *hits,
        min(math.log1p(words), 8.0) / 8,
        sum(ch.isdigit() for ch in text) / max(1, letters),
        min(1.0, 4 * len(_AMOUNT.findall(text)) / max(1, words)),
    ]


@cache
def _weights() -> tuple[list[list[float]], list[float]]:
    d = json.loads(WEIGHTS.read_text(encoding="utf-8"))
    if tuple(d["labels"]) != LABELS or tuple(d["features"]) != FEATURES:
        raise RuntimeError(f"{WEIGHTS.name} was fitted for other features; run `python -m ppeval classifier`")
    return d["weights"], d["bias"]


def classify_text(text: str) -> PageLabel:
    w, b = _weights()
    x = features(text)
    z = [bi + sum(wi * xi for wi, xi in zip(row, x, strict=True)) for row, bi in zip(w, b, strict=True)]
    top = max(z)
    e = [math.exp(v - top) for v in z]
    p = {k: v / sum(e) for k, v in zip(LABELS, e, strict=True)}
    best = max(LABELS, key=p.__getitem__)
    return PageLabel(best, p[best], p)
