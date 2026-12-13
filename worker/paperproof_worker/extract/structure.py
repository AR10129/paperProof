"""The section map of a contract: main agreement, exhibits, amendments, and their sections.

A contract file is often several texts bound together. Which of them a term comes from decides
whether it counts: an amendment overrides the agreement before it, an exhibit only adds to it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

BODY, EXHIBIT, AMENDMENT = "agreement", "exhibit", "amendment"
MIN_PART_WORDS = 40  # between two headings there must be a text, or they are a table of contents

_ORDINAL = r"(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|\d{1,2}(?:st|nd|rd|th))"
# "12. Amendment" is a clause about amendments; "Amendment No. 2" and "First Amendment to" are one.
_AMENDMENT = re.compile(
    rf"^\W*(?:{_ORDINAL}\s+amendment\b|amendment\s*(?:no\b\.?|number|#)\s*\w+"
    r"|(?:amendment|addendum)\s+(?:agreement\s+)?to\s+\w+)",
    re.I,
)
# An EDGAR file is itself "Exhibit 10.2": a number with a point is that label, not a part.
_EXHIBIT = re.compile(
    r"^\W*(?:exhibit|schedule|annex|appendix|attachment)\s+(?:[A-Z]{1,2}|[IVX]{1,5}|\d{1,2})(?:-\d{1,2})?"
    r"(?=$|\s*[-:–—.(]\s*(?!\d)|\s+[A-Z])"
)
_CASE = re.compile(r"^\W*(exhibit|schedule|annex|appendix|attachment)", re.I)


@dataclass
class Part:
    kind: str
    title: str
    blocks: list[dict[str, Any]] = field(default_factory=list)

    @property
    def pages(self) -> tuple[int, int]:
        n = [int(b["page_no"]) for b in self.blocks]
        return min(n), max(n)


def _line(b: dict[str, Any]) -> str:
    return re.sub(r"\s+", " ", b["text"]).strip()


# "Amendment ... for the State of Illinois" applies only to a franchisee there.
_CONDITIONAL = re.compile(r"\bfor the (?:state|commonwealth) of\b", re.I)


def _is_amendment(text: str, rest: list[dict[str, Any]]) -> bool:
    if _CONDITIONAL.search(text):
        return False
    if len(text) > 160 or not _AMENDMENT.match(text) or text.endswith((";", ",")):
        return False
    follows = " ".join(_line(b) for b in rest[:12])[:2500]
    return re.search(r"\bamend", follows, re.I) is not None and "agreement" in follows.lower()


def is_exhibit_heading(text: str) -> bool:
    head = _CASE.sub(lambda m: m[0].lower(), text)
    conditional = _AMENDMENT.match(text) is not None and _CONDITIONAL.search(text) is not None
    return (len(text) <= 100 and _EXHIBIT.match(head) is not None) or conditional


def split_parts(ir: dict[str, Any]) -> list[Part]:
    blocks = [
        b
        for b in sorted(ir["blocks"], key=lambda b: b["reading_order"])
        if not b["boilerplate"] and b["text"].strip()
    ]
    if not blocks:
        return []
    parts: list[Part] = [Part(BODY, "")]
    words = 0
    for i, b in enumerate(blocks):
        text = _line(b)
        first = len(parts) == 1 and words < MIN_PART_WORDS
        if b["type"] != "table" and _is_amendment(text, blocks[i + 1 :]):
            if first:  # the file opens with an amendment: the agreement itself is not in it
                parts[0].kind = AMENDMENT
                parts[0].title = parts[0].title or text
            elif words >= MIN_PART_WORDS:
                parts.append(Part(AMENDMENT, text))
                words = 0
        elif b["type"] != "table" and not first and words >= MIN_PART_WORDS and is_exhibit_heading(text):
            parts.append(Part(EXHIBIT, text))
            words = 0
        parts[-1].blocks.append(b)
        words += len(text.split())
    return [p for p in parts if p.blocks]


def section_map(parts: list[Part]) -> list[dict[str, Any]]:
    """What is stored and shown: every part with its numbered top-level sections."""
    out = []
    for p in parts:
        sections: list[dict[str, Any]] = []
        seen: set[str] = set()
        for b in p.blocks:
            path = b["section_path"]
            if len(path) != 1 or path[0] in seen:
                continue
            seen.add(path[0])
            sections.append({"number": path[0], "title": _line(b)[:80], "page": b["page_no"]})
        start, end = p.pages
        out.append(
            {
                "kind": p.kind,
                "title": p.title[:160],
                "page_start": start,
                "page_end": end,
                "sections": sections,
            }
        )
    return out
