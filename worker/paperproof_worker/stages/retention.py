"""Removes the files and then the text of a deleted document (ADR-0026).

`delete_document` in the database hid it already and stopped its queued jobs. This job can be
repeated at any point: files first, then the rows, in the transaction that completes the job.
"""

from __future__ import annotations

from typing import Any

import psycopg

from paperproof_worker.errors import StageError
from paperproof_worker.queue import Job
from paperproof_worker.stages.base import StageContext, StageResult


class RetentionStage:
    name = "retention"
    version = "1"
    running_status = None

    def run(self, job: Job, ctx: StageContext) -> StageResult:
        doc = job.input.get("document_id")
        if not isinstance(doc, str) or not doc or "/" in doc:
            raise StageError("bad_input", "retention job without document", retryable=False)
        if ctx.db is None:
            raise StageError("no_database", "retention needs a database", retryable=False)
        raw = job.input.get("raw_key") or ""
        with ctx.db() as cur:
            cur.execute(
                """SELECT (SELECT deleted_at IS NOT NULL FROM documents WHERE id = %(doc)s) AS deleted,
                          EXISTS (SELECT 1 FROM jobs WHERE status = 'running' AND id <> %(job)s
                                   AND (document_id = %(doc)s OR input ->> 'document_id' = %(doc)s)) AS busy,
                          EXISTS (SELECT 1 FROM documents WHERE raw_key = %(raw)s AND id <> %(doc)s
                                   AND deleted_at IS NULL) AS shared""",
                {"doc": doc, "job": job.id, "raw": raw},
            )
            row = cur.fetchone()
        if row is None or not row["deleted"]:
            raise StageError("not_deleted", f"{doc} is not marked as deleted", retryable=False)
        if row["busy"]:  # it could still write files
            raise StageError("document_busy", "another stage is still working on it", retryable=True)
        own = f"tenant/{job.tenant_id}/"
        try:
            keys = ctx.blob.list(f"{own}documents/{doc}/")
            # Before M9 files were stored by content, so a later upload may use the same one.
            if raw.startswith(own) and raw not in keys and not row["shared"]:
                keys.append(raw)
            for k in keys:
                ctx.blob.delete(k)
            left = ctx.blob.list(f"{own}documents/{doc}/")
        except Exception as e:
            raise StageError("storage_unavailable", f"cannot delete files: {e}", retryable=True) from e
        if left:
            raise StageError("files_left", f"{len(left)} files are still there", retryable=True)

        def purge(cur: psycopg.Cursor[dict[str, Any]]) -> None:
            cur.execute("SELECT purge_document(%s)", (doc,))

        return StageResult(output={"files": len(keys)}, extra_writes=purge)
