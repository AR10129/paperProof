"""index and qa: the side jobs that make documents searchable and answer questions (ADR-0025).

Neither is a step of a document. Both run in a worker of their own, so a question does not wait
behind a file that takes minutes to read.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from paperproof_worker.errors import StageError
from paperproof_worker.qa import index
from paperproof_worker.qa.answer import ANSWERER_VERSION, answer
from paperproof_worker.qa.chunk import Chunk, chunk_document
from paperproof_worker.qa.models import load_models
from paperproof_worker.qa.search import Scope
from paperproof_worker.queue import Job, NextJob
from paperproof_worker.stages.base import StageContext, StageResult, idempotency_key
from paperproof_worker.stages.understand import isolated, need, read_json
from paperproof_worker.steps import ir_part

Cursor = psycopg.Cursor[dict[str, Any]]
# Passages per job, about 20 s of work. A long document is indexed in several jobs, so that a
# question is answered in between.
BATCH = 64


def _db(ctx: StageContext) -> AbstractContextManager[Cursor]:
    if ctx.db is None:
        raise StageError("unexpected", "no database for this stage", retryable=False)
    return ctx.db()


def _chunks(ir: dict[str, Any], parts: list[dict[str, Any]]) -> list[tuple[str, int, Chunk]]:
    return [
        (p["id"], n, c)
        for p in parts
        for n, c in enumerate(chunk_document(ir_part(ir, p["page_start"], p["page_end"]), p["doc_type"]))
    ]


class IndexStage:
    name = "index"
    version = "1"
    running_status = None

    def run(self, job: Job, ctx: StageContext) -> StageResult:
        doc, ir_key, ir_sha = need(job, "document_id", "ir_key", "ir_sha256")
        first = int(job.input.get("first", 0))
        with _db(ctx) as cur:
            cur.execute(
                """SELECT s.id, s.page_start, s.page_end, s.doc_type
                     FROM sub_documents s JOIN documents d ON d.id = s.document_id
                    WHERE s.document_id = %s AND d.deleted_at IS NULL ORDER BY s.page_start, s.id""",
                (doc,),
            )
            parts = cur.fetchall()
        if not parts:  # deleted in the meantime
            return StageResult(output={"passages": 0})
        ir = read_json(ctx, ir_key, ir_sha)
        # The text is hostile and regular expressions read it: in the child, with a deadline.
        chunks = isolated(ctx, len(ir["pages"]), _chunks, ir, parts)
        batch = chunks[first : first + BATCH]
        vectors = load_models().embed([index.with_heading(c.part, c.text) for _, _, c in batch])
        last = first + BATCH >= len(chunks)

        def write(cur: Cursor) -> None:
            if first == 0:
                cur.execute("DELETE FROM chunks WHERE document_id = %s", (doc,))
            index.insert(cur, job.tenant_id, doc, batch, vectors)
            if last:
                cur.execute(
                    "UPDATE documents SET index_status = 'ready', index_version = %s WHERE id = %s",
                    (index.INDEX_VERSION, doc),
                )

        rest = {**job.input, "first": first + BATCH}
        key = idempotency_key("index", job.id, str(first + BATCH))
        return StageResult(
            output={"passages": len(batch), "first": first, "of": len(chunks)},
            extra_writes=write,
            next_jobs=[]
            if last
            else [NextJob("index", key, rest, {"index": index.INDEX_VERSION}, side=True)],
        )


class QAStage:
    name = "qa"
    version = "1"
    running_status = None

    def run(self, job: Job, ctx: StageContext) -> StageResult:
        (qid,) = need(job, "question_id")
        with _db(ctx) as cur:
            cur.execute("SELECT question, scope FROM questions WHERE id = %s AND status = 'pending'", (qid,))
            q = cur.fetchone()
            if q is None:
                raise StageError("bad_input", "no such open question", retryable=False)
            found = answer(cur, q["question"], Scope.from_json(q["scope"]), load_models())

        def write(cur: Cursor) -> None:
            # A document may have been deleted while the question was open.
            ids = [c.document_id for c in found]
            cur.execute(
                "SELECT id FROM documents WHERE id = ANY(%s) AND deleted_at IS NULL FOR SHARE", (ids,)
            )
            live = {r["id"] for r in cur.fetchall()}
            kept = [c for c in found if c.document_id in live]
            cur.execute(
                """UPDATE questions SET status = %s, answer = %s, versions = %s, finished_at = now()
                    WHERE id = %s""",
                (
                    "answered" if kept else "not_found",
                    (kept[0].highlight or kept[0].quote) if kept else None,
                    Jsonb({"answerer": ANSWERER_VERSION, "index": index.INDEX_VERSION}),
                    qid,
                ),
            )
            for n, c in enumerate(kept):
                cur.execute(
                    """INSERT INTO citations (question_id, citation_no, tenant_id, document_id,
                                              sub_document_id, quote, highlight, part, section_path,
                                              places, score)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (
                        qid, n, job.tenant_id, c.document_id, c.sub_document_id, c.quote, c.highlight,
                        c.part, c.section_path, Jsonb(c.places), c.score,
                    ),
                )  # fmt: skip

        # The answer itself stays out of the job log.
        return StageResult(output={"citations": len(found)}, extra_writes=write)
