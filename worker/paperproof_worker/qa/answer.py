"""Answer a question with text that is in the documents, or say that it is not there (ADR-0025).

The answer is always a quote: nothing is written, so nothing can be made up. What can go wrong is
quoting the wrong place, which is why a weak match is refused.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from dataclasses import field as default
from typing import Any

import psycopg

from paperproof_worker.qa.fields import FIELDS_VERSION, INSTEAD, field_for
from paperproof_worker.qa.index import with_heading
from paperproof_worker.qa.models import READER_MODEL, RERANK_MODEL, Models
from paperproof_worker.qa.search import Found, Scope, numbers_in, search
from paperproof_worker.validate.ground import MIN_SCORE, value_in_quote

# Chosen on dev/calibration (evals/reports/m8-questions).
RERANK = 20  # of the passages that were found
READ = 5  # of these, best first
REFUSE_BELOW = 8.0
MEANT = 20.0  # weight of "this document fits the names in the question" against the reranker
OTHERS = 0.7  # documents that fit the names less than this, relative to the best, are not cited
CITATIONS = 3
ANSWERER_VERSION = f"quote.v1:{FIELDS_VERSION}:{RERANK_MODEL}:{READER_MODEL}"

Cursor = psycopg.Cursor[dict[str, Any]]
Ranked = tuple[float, Found, str]  # score, passage, what the models read


@dataclass(frozen=True)
class Citation:
    document_id: str
    sub_document_id: str
    quote: str
    highlight: str | None  # the short answer, a part of quote
    score: float
    part: str = ""
    section_path: list[str] = default(default_factory=list)
    places: list[dict[str, Any]] = default(default_factory=list)
    field: str | None = None  # the extracted field this is, else it was read from the passages


# Where a quote may begin or end. Not after a colon: "Invoice No: 77" belongs together. A line
# that goes on in lower case goes on after the line break (a column or page ended).
_BREAK = re.compile(r"""(?<![.;:?!"”])\n(?![a-z])|(?<=[.;:?!"”])\n|(?<=[.;?!])["”)]?\ +(?=[A-Z("“\[])""")
_NOT_END = re.compile(
    r"\b(?:Inc|Ltd|Co|Corp|LLC|No|Nos|Sec|Section|Art|Article|vs|Mr|Mrs|Ms|Dr|St|e\.g|i\.e|[A-Z]|\d+)\.$"
)


def quote_around(text: str, start: int, end: int) -> tuple[int, int]:
    """The whole sentences, or lines, that hold text[start:end]."""
    a, z = 0, len(text)
    for m in _BREAK.finditer(text):
        if text[m.start()] != "\n" and _NOT_END.search(text[max(0, m.start() - 12) : m.start()]):
            continue
        if m.end() <= start:
            a = m.end()
        elif m.start() >= end:
            z = m.start() + len(m.group().rstrip())
            break
    return a, z


def cite(f: Found, start: int, end: int, score: float) -> Citation | None:
    """None when the quote cannot be shown on a page: an answer nobody can check is not an answer."""
    a, z = quote_around(f.text, start, end)
    quote, highlight = f.text[a:z], f.text[start:end].strip()
    places = [
        {"block_id": p["block_id"], "page": p["page"], "bbox": p["bbox"]}
        for p in f.pieces
        if p["start"] < z and p["end"] > a
    ]
    if not highlight or not places or highlight not in quote:
        return None
    return Citation(f.document_id, f.sub_document_id, quote, highlight, score, f.part, f.section_path, places)


def cite_field(f: Found, row: dict[str, Any], score: float) -> Citation | None:
    """An extracted value with the evidence it was read from. `f` says which document it is in."""
    corrected = row["final_source"] == "human" and row["final_value"] != row["value"]
    value = row["final_value"] if corrected else row["raw_value"]
    evidence = [e for e in row["evidence"] if e["page"] and e["bbox"] and e["grounding_score"] >= MIN_SCORE]
    if value is None or not evidence or len(evidence) < len(row["evidence"]):
        return None
    quote = "\n".join(dict.fromkeys(e["quote"] for e in evidence))
    values = value if isinstance(value, list) else [value]
    texts = [str(v["amount"]) if isinstance(v, dict) else str(v) for v in values]
    if corrected and not all(value_in_quote(row["field"], t, quote) for t in texts):
        return None  # the evidence is for the value that was wrong
    short = texts[0] if len(texts) == 1 and texts[0] in quote else None
    places = [{"block_id": e["block_id"], "page": e["page"], "bbox": e["bbox"]} for e in evidence]
    part = str((row["origin"] or {}).get("part") or "")
    return Citation(f.document_id, f.sub_document_id, quote, short, score, part, [], places, row["field"])


def without_numbers(question: str) -> str:
    """ "total of invoice 4711" -> "total": the number says which document, not what about it."""
    for n in numbers_in(question):
        question = re.sub(
            rf"(?:\b(?:in|of|for|on|from)\s+)?(?:the\s+)?(?:\b(?:invoice|bill|order|receipt|contract)\s+)?"
            rf"(?:\b(?:no|number)\b\.?\s*)?#?{re.escape(n)}",
            "", question, flags=re.I,
        )  # fmt: skip
    return re.sub(r"\s+([?.!,])", r"\1", re.sub(r"\s+", " ", question)).strip(" .,")


def from_fields(cur: Cursor, question: str, ranked: list[Ranked], models: Models) -> list[Citation]:
    """The field the question is about, from the documents with the best passages, in that order."""
    vector = models.embed([without_numbers(question)], query=True)[0]
    documents: dict[str, tuple[float, Found]] = {}
    for score, f, _ in ranked:
        documents.setdefault(f.sub_document_id, (score, f))
    out = []
    for score, f in documents.values():
        if name := field_for(f.doc_type, vector):
            cur.execute(
                """SELECT field, value, raw_value, final_value, final_source, evidence, origin
                     FROM extractions
                    WHERE sub_document_id = %s AND field = ANY (%s) AND status <> 'not_found'
                    ORDER BY field = %s DESC LIMIT 1""",
                (f.sub_document_id, [name, INSTEAD.get(name, name)], name),
            )
            if (row := cur.fetchone()) and (c := cite_field(f, row, score)):
                out.append(c)
    return out


def from_passages(question: str, ranked: list[Ranked], models: Models, least: float) -> list[Citation]:
    out: list[tuple[float, Citation]] = []
    spans = models.read(question, [text for _, _, text in ranked])
    for (rank, f, text), span in zip(ranked, spans, strict=True):
        head = len(text) - len(f.text)
        score = span.score + rank
        if span.start < head or score < least:
            continue
        if c := cite(f, span.start - head, span.end - head, score):
            out.append((score + MEANT * f.meant, c))
    return [c for _, c in sorted(out, key=lambda x: -x[0])]


def retrieve(cur: Cursor, question: str, scope: Scope, models: Models) -> tuple[list[Found], list[Ranked]]:
    """What the search found, and the best of it after reranking."""
    vector = models.embed([question], query=True)[0]
    found = search(cur, question, vector, scope)
    texts = [with_heading(f.part, f.text) for f in found[:RERANK]]
    scored = zip(models.rerank(question, texts), found, texts, strict=False)
    best = max((f.meant for f in found), default=0.0)
    meant = [x for x in scored if x[1].meant >= OTHERS * best]
    return found, sorted(meant, key=lambda x: -(x[0] + MEANT * x[1].meant))


def respond(cur: Cursor, question: str, ranked: list[Ranked], models: Models) -> list[Citation]:
    """Best first. Empty: not found."""
    top = ranked[:READ]
    cited = from_fields(cur, question, top, models) or from_passages(question, top, models, REFUSE_BELOW)
    return cited[:CITATIONS]


def answer(cur: Cursor, question: str, scope: Scope, models: Models) -> list[Citation]:
    _, ranked = retrieve(cur, question, scope, models)
    return respond(cur, question, ranked, models)
