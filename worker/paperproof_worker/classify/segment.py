"""Label every page, then cut the file into the documents it contains (EDGE_CASES #8)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from paperproof_worker.classify.model import LABELS, PageLabel, classify_text
from paperproof_worker.extract.layout import build_lines
from paperproof_worker.extract.rules import LABELS as FIELD_LABELS
from paperproof_worker.extract.rules import find_labelled
from paperproof_worker.extract.structure import is_exhibit_heading

CERTAIN = 0.7  # below this a page takes the label of its document, not the other way round
MIN_WORDS = 5
_PAGE_OF = re.compile(r"\bpage\s*:?\s*(\d{1,3})\s*(?:of|/)\s*(\d{1,3})\b", re.I)


@dataclass
class Segment:
    page_start: int
    page_end: int
    doc_type: str
    confidence: float


def page_text(ir: dict[str, Any], page_no: int) -> str:
    blocks = sorted(
        (b for b in ir["blocks"] if b["page_no"] == page_no and b["text"].strip()),
        key=lambda b: b["reading_order"],
    )
    return "\n".join(b["text"] for b in blocks)


def _page_of(text: str) -> tuple[int, int] | None:
    found = {(int(a), int(b)) for a, b in _PAGE_OF.findall(text) if 1 <= int(a) <= int(b)}
    return found.pop() if len(found) == 1 else None


def _starts_an_exhibit(text: str) -> bool:
    return any(is_exhibit_heading(line) for line in text.splitlines()[:3])


def _field(ir: dict[str, Any], page_no: int, doc_type: str, name: str) -> str | None:
    page = {
        **ir,
        "blocks": [b for b in ir["blocks"] if b["page_no"] == page_no],
        "tables": [t for t in ir["tables"] if page_no in t["page_nos"]],
    }
    c = find_labelled(build_lines(page), name, FIELD_LABELS[doc_type][name])
    return str(c.value) if c else None


def classify_document(ir: dict[str, Any]) -> tuple[dict[int, PageLabel], list[Segment]]:
    """Labels for every page with text, and the documents found, in page order."""
    labels: dict[int, PageLabel] = {}
    groups: list[list[int]] = []
    ident: str | None = None  # the invoice number of the open document
    total_seen = False
    for p in sorted(ir["pages"], key=lambda p: int(p["page_no"])):
        n = int(p["page_no"])
        text = page_text(ir, n)
        lab = classify_text(text) if len(text.split()) >= MIN_WORDS else None
        if lab:
            labels[n] = lab
        if not groups:
            groups.append([n])
        elif lab is None:  # a blank page or a cover without text belongs to what precedes it
            groups[-1].append(n)
            continue
        else:
            kind = _vote(groups[-1], labels)
            counter = _page_of(text)
            number = _field(ir, n, "invoice", "invoice_number") if lab.label == "invoice" else None
            total = _field(ir, n, "receipt", "total_amount") if lab.label == "receipt" else None
            if kind is None:
                new = False
            elif counter and counter[0] > 1:
                new = False  # "Page 2 of 3" continues, whatever it looks like
            elif kind == "contract" and (lab.label == "other" or _starts_an_exhibit(text)):
                new = False  # signature pages, forms and price lists bound into a contract are part of it
            elif lab.label != kind:
                new = lab.confidence >= CERTAIN
            elif kind == "invoice":
                new = (counter is not None and counter[0] == 1) or bool(number and ident and number != ident)
            elif kind == "receipt":
                new = total is not None and total_seen  # a receipt ends with its total
            else:
                new = False  # exhibits of a contract restart their page numbers and are part of it
            if new:
                groups.append([n])
                ident, total_seen = None, False
            else:
                groups[-1].append(n)
        if lab:
            if lab.label == "invoice" and ident is None:
                ident = _field(ir, n, "invoice", "invoice_number")
            if lab.label == "receipt":
                total_seen = total_seen or _field(ir, n, "receipt", "total_amount") is not None
    return labels, [_segment(g, labels) for g in groups]


def _vote(pages: list[int], labels: dict[int, PageLabel]) -> str | None:
    """The first page that is read with certainty decides: terms of sale printed behind an invoice
    read like a contract. Without such a page, all pages vote."""
    known = [labels[p] for p in pages if p in labels]
    if not known:
        return None
    sure = next((x.label for x in known if x.confidence >= CERTAIN), None)
    return sure or max(LABELS, key=lambda k: sum(x.probs[k] for x in known))


def _segment(pages: list[int], labels: dict[int, PageLabel]) -> Segment:
    known = [labels[p] for p in pages if p in labels]
    kind = _vote(pages, labels)
    if kind is None:  # nothing readable: not a guess, and not a confident "other"
        return Segment(pages[0], pages[-1], "other", 0.0)
    return Segment(pages[0], pages[-1], kind, max(x.probs[kind] for x in known))
