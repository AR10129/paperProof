"""Find the sentences of a contract that hold a given kind of clause (ADR-0023).

One small linear model per clause type, over the words and short phrases of one sentence. The
weights are a readable JSON file fitted by `python -m ppeval clauses --train` on lawyer-annotated
contracts (CUAD v1, The Atticus Project, CC BY 4.0). Running it needs no ML library.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from functools import cache
from itertools import pairwise
from pathlib import Path
from typing import Any

CLAUSES_VERSION = "clauses.v2"
WEIGHTS = Path(__file__).with_name("clauses.v2.json")

# Our field -> CUAD category. The last three only locate the sentence a value is then read from.
CLAUSES: dict[str, str] = {
    "assignment": "Anti-Assignment",
    "liability_cap": "Cap On Liability",
    "uncapped_liability": "Uncapped Liability",
    "renewal_term": "Renewal Term",
    "renewal_notice_days": "Notice Period To Terminate Renewal",
    "termination_for_convenience": "Termination For Convenience",
    "change_of_control": "Change Of Control",
    "non_compete": "Non-Compete",
    "exclusivity": "Exclusivity",
    "no_solicit_employees": "No-Solicit Of Employees",
    "right_of_first_refusal": "Rofr/Rofo/Rofn",
    "license_grant": "License Grant",
    "ip_assignment": "Ip Ownership Assignment",
    "covenant_not_to_sue": "Covenant Not To Sue",
    "minimum_commitment": "Minimum Commitment",
    "revenue_share": "Revenue/Profit Sharing",
    "audit_rights": "Audit Rights",
    "insurance": "Insurance",
    "warranty_duration": "Warranty Duration",
}
LOCATE: dict[str, str] = {
    "governing_law": "Governing Law",
    "expiration_date": "Expiration Date",
    "effective_date": "Effective Date",
}
MAX_TOKENS = 250
MIN_CHARS = 15

_BREAK = re.compile(r"(?<=[.;:])\s+(?=[A-Z(\"'“\d])")
# "Inc.", "Section 5.", "1." and "(a)." do not end a sentence.
_NOT_END = re.compile(
    r"(?:\b(?:Inc|Ltd|Co|Corp|No|Nos|Sec|Section|Art|Article|vs|Mr|Mrs|Ms|Dr|St|e\.g|i\.e)|\b[A-Z]"
    r"|(?:^|\s)\(?[\dA-Za-z.]{1,6}\)?)\.$"
)


def sentence_spans(text: str) -> list[tuple[int, int]]:
    """(start, end) of every sentence of one paragraph whose whitespace is already collapsed."""
    out: list[tuple[int, int]] = []
    start = 0
    for m in _BREAK.finditer(text):
        if text[m.start() - 1] == "." and _NOT_END.search(text[max(start, m.start() - 12) : m.start()]):
            continue
        out.append((start, m.start()))
        start = m.end()
    if start < len(text):
        out.append((start, len(text)))
    return out


@dataclass(frozen=True)
class Sentence:
    text: str
    pieces: tuple[tuple[str, str], ...]  # (block_id, the part of the sentence printed in that block)


def sentences(blocks: list[dict[str, Any]]) -> list[Sentence]:
    """Sentences in reading order. One that runs over a column or page break is put together again."""
    paragraphs: list[list[tuple[str, str]]] = []
    for b in blocks:
        text = re.sub(r"\s+", " ", b["text"]).strip()
        if b["boilerplate"] or not text:
            continue
        before = paragraphs[-1][-1][1] if paragraphs else ""
        if before and before[-1] not in '.;:?!"”' and text[0].islower():
            paragraphs[-1].append((b["block_id"], text))
        else:
            paragraphs.append([(b["block_id"], text)])
    out: list[Sentence] = []
    for para in paragraphs:
        text = " ".join(t for _, t in para)
        for a, z in sentence_spans(text):
            pieces, pos = [], 0
            for block_id, t in para:
                lo, hi = max(a, pos), min(z, pos + len(t))
                if lo < hi and (part := text[lo:hi].strip()):
                    pieces.append((block_id, part))
                pos += len(t) + 1
            out.append(Sentence(text[a:z], tuple(pieces)))
    return out


def grams(text: str) -> set[str]:
    """Words, pairs and triples. Every number is the same word: what it says is not how it is found."""
    t = re.findall(r"[a-z]+|\d+|[$%]", re.sub(r"\d[\d,.]*", "0", text.lower()))[:MAX_TOKENS]
    pairs = (" ".join(p) for p in pairwise(t))
    triples = (" ".join(p) for p in zip(t, t[1:], t[2:], strict=False))
    return {*t, *pairs, *triples}


@dataclass(frozen=True)
class ClauseModel:
    threshold: float
    bias: float
    weights: dict[str, float]

    def probability(self, g: set[str]) -> float:
        z = self.bias + sum(self.weights.get(x, 0.0) for x in g)
        return 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))


@cache
def models() -> dict[str, ClauseModel]:
    d = json.loads(WEIGHTS.read_text(encoding="utf-8"))
    if d["version"] != CLAUSES_VERSION or set(d["clauses"]) != CLAUSES.keys() | LOCATE.keys():
        raise RuntimeError(f"{WEIGHTS.name} is for other clauses; run `python -m ppeval clauses --train`")
    return {k: ClauseModel(c["threshold"], c["bias"], c["weights"]) for k, c in d["clauses"].items()}


@dataclass(frozen=True)
class Hit:
    sentence: Sentence
    probability: float


def find_clauses(sents: list[Sentence], limit: int = 3) -> dict[str, list[Hit]]:
    """Per clause the sentences above its threshold, the most likely first."""
    found: dict[str, list[Hit]] = {k: [] for k in models()}
    for s in sents:
        if len(s.text) < MIN_CHARS:
            continue
        g = grams(s.text)
        for name, m in models().items():
            p = m.probability(g)
            if p >= m.threshold:
                found[name].append(Hit(s, p))
    return {k: sorted(v, key=lambda h: -h.probability)[:limit] for k, v in found.items() if v}
