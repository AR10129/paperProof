"""Passages of a document, with their vectors, as rows of `chunks`."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import psycopg
from psycopg.types.json import Jsonb
from ulid import ULID

from paperproof_worker.qa.chunk import CHUNKER_VERSION, Chunk
from paperproof_worker.qa.models import EMBEDDING_MODEL, Floats
from paperproof_worker.qa.search import vector_literal

INDEX_VERSION = f"{CHUNKER_VERSION}:{EMBEDDING_MODEL}"


def with_heading(part: str, text: str) -> str:
    """What the models see: the same clause means something else in an amendment."""
    return f"{part}\n{text}" if part else text


def insert(
    cur: psycopg.Cursor[Any], tenant: str, doc: str, chunks: Sequence[tuple[str, int, Chunk]], vectors: Floats
) -> None:
    """chunks: (sub_document_id, number within it, passage)."""
    cur.executemany(
        """INSERT INTO chunks (id, tenant_id, document_id, sub_document_id, chunk_no, kind, part,
                               section_path, pages, text, pieces, embedding)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)
           ON CONFLICT (sub_document_id, chunk_no) DO NOTHING""",  # two runs of the same text
        [
            (
                f"chk_{ULID()}", tenant, doc, sub, n, r["kind"], r["part"], r["section"], r["pages"],
                r["text"], Jsonb(r["pieces"]), vector_literal(v),
            )
            for (sub, n, r), v in zip(((s, n, c.as_row()) for s, n, c in chunks), vectors, strict=True)
        ],
    )  # fmt: skip
