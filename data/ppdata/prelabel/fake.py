"""Deterministic fake labeler for tests and dry runs: no network, no key."""

from __future__ import annotations

import re

from ppdata.prelabel.base import PROMPT_VERSION, LabelResult

_PATTERNS = (
    (
        "invoice_number",
        re.compile(r"(?:invoice|inv)\s*(?:no\.?|number|#)\s*[:#]?\s*([A-Z0-9][A-Z0-9\-/]{2,})", re.I),
    ),
    ("total_amount", re.compile(r"\btotal\b[^\n\d$€£-]{0,20}([$€£]?\s?-?[\d.,]+\d)", re.I)),
    ("invoice_date", re.compile(r"(?:invoice\s+)?date\s*[:]?\s*(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4})", re.I)),
)


class FakeLabeler:
    name = "fake"
    model = "regex-v1"

    def label(self, pdf: bytes, mime: str, category_hint: str, page_texts: list[str]) -> LabelResult:
        del pdf, mime
        fields = []
        for name, rx in _PATTERNS:
            for page_no, text in enumerate(page_texts, start=1):
                m = rx.search(text)
                if m:
                    line = next((ln for ln in text.splitlines() if m.group(1) in ln), m.group(0))
                    fields.append(
                        {"name": name, "value": m.group(1).strip(), "quote": line.strip(), "page": page_no}
                    )
                    break
        doc_type = "invoice" if category_hint in ("invoice", "messy_scan") else "contract"
        return LabelResult(
            labeler=self.name,
            model=self.model,
            model_version="1",
            prompt_version=PROMPT_VERSION,
            doc_type=doc_type,
            fields=fields,
            line_items=[],
        )
