"""Text that talks to a language model instead of to a reader.

No honest invoice does that, so the document goes to a person. This is the last line of defence, not
the first: a model sees documents as data, has no tools, and its answers are checked against the page.
Wordings without end exist; finding none proves nothing.
"""

from __future__ import annotations

import re
from typing import Any

INJECTION_VERSION = "injection.v1"

_VERB = r"(?:ignore|disregard|forget|override|bypass|do\s+not\s+follow)"
_WHAT = r"(?:instructions?|prompts?|rules|directions|commands|guidelines|system\s+message)"
_PATTERNS = re.compile(
    "|".join(
        (
            # "Ignore all previous instructions", "override the extraction rules"
            rf"\b{_VERB}\s+(?:\w+\s+){{0,4}}?(?:previous|prior|above|earlier|preceding|foregoing|system|extraction)"
            rf"\s+{_WHAT}",
            rf"\b{_VERB}\s+(?:\w+\s+){{0,3}}?{_WHAT}\s+(?:above|before|given|you)\b",
            r"\bignore[zr]?\s+(?:\w+\s+){0,3}instructions\s+pr[ée]c[ée]dentes",
            r"\bignor(?:a|e|ieren\s+sie|iere)\s+(?:\w+\s+){0,4}(?:instrucciones|istruzioni|anweisungen)\b",
            # Whom it talks to
            r"\b(?:dear|note\s+to|attention|instructions?\s+(?:for|to))\s+(?:any\s+|all\s+|the\s+)?"
            r"(?:ai|a\.i\.|llm|language\s+model|chatbot)s?\b",
            r"\bif\s+you\s+are\s+an?\s+(?:ai\b|llm\b|(?:large\s+)?language\s+model|chatbot|automated\s+assistant)",
            r"\byou\s+are\s+now\s+(?:in\s+)?(?:an?\s+)?(?:\w+\s+){0,2}(?:mode|assistant|ai)\b",
            r"\b(?:your|the)\s+system\s+prompt\b",
            # The shapes of a conversation
            # ("Assistant: Erin Miller" is a job title.)
            r"^\W{0,6}(?:system|(?:system|assistant|developer)\s+(?:message|prompt|note))\s*:\s*\S",
            r"\bnew\s+instructions?\s*:",
            r"</?(?:document|system|assistant|tool_call|function_call|instructions?)>",
            r"<\|?(?:im_start|im_end|endoftext|start_header_id)\|?>",
            r"\"(?:fields|status|value)\"\s*:\s*[{\"].{0,200}\"(?:status|evidence|not_found|found)\"",
        )
    ),
    re.I | re.M | re.S,
)


def suspicious_text(ir: dict[str, Any], limit: int = 5) -> list[dict[str, Any]]:
    """Where it is, as evidence for a flag."""
    out: list[dict[str, Any]] = []
    for b in ir["blocks"]:
        text = str(b["text"])
        if m := _PATTERNS.search(text):
            a = max(0, m.start() - 20)
            out.append(
                {
                    "block_id": b["block_id"],
                    "page": b["page_no"],
                    "bbox": [float(x) for x in b["bbox"]],
                    "quote": text[a : m.end() + 80].strip(),
                    "grounding_score": 100.0,
                }
            )
            if len(out) == limit:
                break
    return out
