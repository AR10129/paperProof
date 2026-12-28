"""Hybrid search: by meaning (pgvector) and by words (full text), joined by rank (ADR-0010)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import psycopg

from paperproof_worker.qa.models import Floats

EACH = 50  # how many each method contributes
RRF_K = 60

_YEAR = re.compile(r"(19|20)\d\d")  # printed as 05/24 as often as in full
_COUNTERPARTY = ["vendor_name", "customer_name", "advertiser_name", "merchant_name", "parties"]
_DATES = ["invoice_date", "date", "effective_date"]


@dataclass(frozen=True)
class Scope:
    """Which documents a question is about. Empty: all of the tenant."""

    document_ids: tuple[str, ...] = ()
    doc_type: str | None = None
    counterparty: str | None = None
    date_from: str | None = None
    date_to: str | None = None

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> Scope:
        return cls(**{**d, "document_ids": tuple(d.get("document_ids") or ())})


@dataclass(frozen=True)
class Found:
    """One passage as stored, with its rank in each method (None: not among the first EACH)."""

    id: str
    document_id: str
    sub_document_id: str
    doc_type: str
    text: str
    part: str
    section_path: list[str]
    pieces: list[dict[str, Any]] = field(default_factory=list)
    by_meaning: int | None = None
    by_words: int | None = None
    meant: float = 0.0  # 0..1: how well the document fits the rare words of the question


def numbers_in(question: str) -> list[str]:
    """Invoice, order and other numbers that the question names: they must be in the document."""
    found = re.findall(r"[\w][\w./-]*[\w]", question.lower())
    digits = {t: sum(c.isdigit() for c in t) for t in found}
    return [
        t
        for t, n in digits.items()
        if (n >= 4 or (n == 3 and any(c.isalpha() for c in t))) and not _YEAR.fullmatch(t)
    ]


def vector_literal(v: Floats) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v.tolist()) + "]"


# Exact scan per tenant: see migration 000007 for when that stops being enough.
_SQL = """
WITH docs AS MATERIALIZED (
  SELECT s.id, s.doc_type FROM sub_documents s JOIN documents d ON d.id = s.document_id
   WHERE d.deleted_at IS NULL
     AND (%(ids)s::text[] IS NULL OR s.document_id = ANY (%(ids)s::text[]))
     AND (%(type)s::text IS NULL OR s.doc_type = %(type)s)
     AND (%(party)s::text IS NULL OR EXISTS (
           SELECT 1 FROM extractions e WHERE e.sub_document_id = s.id AND e.field = ANY (%(party_fields)s)
              AND strpos(lower(coalesce(e.final_value, e.value)::text), lower(%(party)s)) > 0))
     AND ((%(from)s::text IS NULL AND %(to)s::text IS NULL) OR EXISTS (
           SELECT 1 FROM extractions e WHERE e.sub_document_id = s.id AND e.field = ANY (%(date_fields)s)
              AND (coalesce(e.final_value, e.value) #>> '{}')
                  BETWEEN coalesce(%(from)s, '') AND coalesce(%(to)s, '9999')))
     -- "What is the total of invoice 4711?" is not answered from invoice 4712.
     AND NOT EXISTS (
           SELECT 1 FROM unnest(%(numbers)s::text[]) AS n(number) WHERE NOT EXISTS (
             SELECT 1 FROM chunks c WHERE c.sub_document_id = s.id AND strpos(lower(c.text), n.number) > 0))
), query AS (
  -- Any of the words, not all: a question has words its answer does not have.
  SELECT string_agg(quote_literal(lexeme), ' | ')::tsquery AS q
    FROM unnest(to_tsvector('english', %(question)s))
), terms AS (
  -- Which documents have which words of the question. A word that few of them have, such as the
  -- name of a company, says more about which document is meant than one that all have.
  SELECT lexeme, d.id AS doc FROM unnest(to_tsvector('english', %(question)s)), docs d
   WHERE (SELECT count(*) FROM docs) > 1
     AND EXISTS (SELECT 1 FROM chunks c WHERE c.sub_document_id = d.id
                                          AND c.tsv @@ quote_literal(lexeme)::tsquery)
), weights AS (
  SELECT lexeme, ln((SELECT count(*) FROM docs)::float / count(*)) AS w FROM terms GROUP BY lexeme
), meant AS (
  SELECT doc, sum(w) / nullif((SELECT sum(w) FROM weights), 0) AS share
    FROM terms JOIN weights USING (lexeme) GROUP BY doc
), meant_first AS (
  SELECT doc FROM meant WHERE share > 0 ORDER BY share DESC, doc LIMIT 3
), in_meant AS (
  SELECT c.id, row_number() OVER (ORDER BY c.embedding <=> %(vector)s::vector, c.id) AS n
    FROM chunks c JOIN meant_first f ON f.doc = c.sub_document_id
   ORDER BY n LIMIT %(each)s
), meaning AS (
  SELECT c.id, row_number() OVER (ORDER BY c.embedding <=> %(vector)s::vector, c.id) AS n
    FROM chunks c JOIN docs ON docs.id = c.sub_document_id
   ORDER BY n LIMIT %(each)s
), words AS (
  SELECT c.id, row_number() OVER (ORDER BY ts_rank(c.tsv, q, 1) DESC, c.id) AS n
    FROM chunks c JOIN docs ON docs.id = c.sub_document_id, query
   WHERE c.tsv @@ q
   ORDER BY n LIMIT %(each)s
)
SELECT c.id, c.document_id, c.sub_document_id, docs.doc_type, c.text, c.part, c.section_path, c.pieces,
       m.n AS by_meaning, w.n AS by_words, coalesce(meant.share, 0)::float AS meant
  FROM meaning m FULL JOIN words w USING (id) FULL JOIN in_meant i USING (id) JOIN chunks c USING (id)
  LEFT JOIN meant ON meant.doc = c.sub_document_id
  JOIN docs ON docs.id = c.sub_document_id
 ORDER BY coalesce(1.0 / (%(k)s + m.n), 0) + coalesce(1.0 / (%(k)s + w.n), 0)
        + coalesce(1.0 / (%(k)s + i.n), 0) DESC, c.id
"""


def search(cur: psycopg.Cursor[dict[str, Any]], question: str, vector: Floats, scope: Scope) -> list[Found]:
    """Best first. The caller has set the tenant, so row-level security limits what can be found."""
    cur.execute(
        _SQL,
        {
            "ids": list(scope.document_ids) or None,
            "type": scope.doc_type,
            "party": scope.counterparty,
            "party_fields": _COUNTERPARTY,
            "from": scope.date_from,
            "to": scope.date_to,
            "date_fields": _DATES,
            "question": question,
            "numbers": numbers_in(question),
            "vector": vector_literal(vector),
            "each": EACH,
            "k": RRF_K,
        },
    )
    return [Found(**r) for r in cur.fetchall()]
