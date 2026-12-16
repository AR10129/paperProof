"""Worker side of the Postgres job queue (ADR-0002).

Claiming and reaping go through SECURITY DEFINER functions (cross-tenant).
Everything else runs in a transaction with app.tenant_id set, so RLS applies.
Every write to a claimed job is guarded by locked_by = this worker: if the
lease expired and the job was reclaimed, our writes affect 0 rows and the
whole transaction is rolled back (LostLease).
"""

from __future__ import annotations

import json
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

import psycopg
from psycopg.rows import dict_row
from ulid import ULID

from paperproof_worker.backoff import delay_seconds
from paperproof_worker.errors import LostLease, StageError


@dataclass(frozen=True)
class Job:
    id: str
    tenant_id: str
    document_id: str | None
    type: str
    attempts: int
    max_attempts: int
    lease_seconds: int
    input: dict[str, Any]
    versions: dict[str, Any]
    traceparent: str | None
    started_at: datetime | None

    @classmethod
    def from_row(cls, r: dict[str, Any]) -> Job:
        return cls(
            id=r["id"],
            tenant_id=r["tenant_id"],
            document_id=r["document_id"],
            type=r["type"],
            attempts=r["attempts"],
            max_attempts=r["max_attempts"],
            lease_seconds=r["lease_seconds"],
            input=r["input"] or {},
            versions=r["versions"] or {},
            traceparent=r["traceparent"],
            started_at=r["started_at"],
        )


@dataclass
class NextJob:
    type: str
    idempotency_key: str
    input: dict[str, Any] = field(default_factory=dict)
    versions: dict[str, Any] = field(default_factory=dict)
    priority: int = 0
    side: bool = False  # not a step of the document: its failure must not fail the document


def new_job_id() -> str:
    return f"job_{ULID()}"


@contextmanager
def tenant_tx(conn: psycopg.Connection[Any], tenant_id: str) -> Iterator[psycopg.Cursor[dict[str, Any]]]:
    """Transaction with RLS tenant set (transaction-local)."""
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
        yield cur


def claim(conn: psycopg.Connection[Any], worker_id: str, types: tuple[str, ...]) -> Job | None:
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM claim_job(%s, %s)", (worker_id, list(types)))
        row = cur.fetchone()
    return Job.from_row(row) if row else None


def reap(conn: psycopg.Connection[Any]) -> int:
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("SELECT reap_expired_jobs()")
        row = cur.fetchone()
    return int(row[0]) if row else 0


def heartbeat(conn: psycopg.Connection[Any], job: Job, worker_id: str) -> None:
    with tenant_tx(conn, job.tenant_id) as cur:
        cur.execute(
            "UPDATE jobs SET locked_at = now() WHERE id = %s AND locked_by = %s AND status = 'running'",
            (job.id, worker_id),
        )
        if cur.rowcount != 1:
            raise LostLease(job.id)


def expire_documents(conn: psycopg.Connection[Any], limit: int = 200) -> int:
    """Delete what is past its tenant's retention period. Each document gets a `retention` job."""
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("SELECT expire_documents(%s)", (limit,))
        row = cur.fetchone()
    return int(row[0]) if row else 0


def llm_policy(conn: psycopg.Connection[Any], job: Job) -> tuple[str, bool, Decimal]:
    """Where the text may go, whether personal data is hidden first, and what the document may still
    cost: the tenant's cap minus every call already paid for it."""
    with tenant_tx(conn, job.tenant_id) as cur:
        cur.execute(
            """SELECT s.llm_backend, s.redaction_enabled, s.max_cost_usd_per_doc
                      - coalesce((SELECT sum(cost_usd) FROM llm_calls WHERE document_id = %s), 0) AS left_usd
               FROM tenant_settings s WHERE s.tenant_id = %s""",
            (job.document_id, job.tenant_id),
        )
        row = cur.fetchone()
    if row is None:
        raise RuntimeError("tenant has no settings")  # never guess what a tenant allows
    return row["llm_backend"], row["redaction_enabled"], Decimal(row["left_usd"])


def review_threshold(conn: psycopg.Connection[Any], job: Job) -> float | None:
    """The tenant's own threshold, or None for the calibrated one."""
    with tenant_tx(conn, job.tenant_id) as cur:
        cur.execute("SELECT review_threshold FROM tenant_settings WHERE tenant_id = %s", (job.tenant_id,))
        row = cur.fetchone()
    return float(row["review_threshold"]) if row and row["review_threshold"] is not None else None


def set_document_status(conn: psycopg.Connection[Any], job: Job, worker_id: str, status: str) -> None:
    """Mark the document as being processed by this stage (guarded by our lease)."""
    if not job.document_id:
        return
    with tenant_tx(conn, job.tenant_id) as cur:
        cur.execute(
            """UPDATE documents d SET status = %s, updated_at = now()
               FROM jobs j WHERE d.id = %s AND j.id = %s AND j.locked_by = %s AND j.status = 'running'""",
            (status, job.document_id, job.id, worker_id),
        )
        if cur.rowcount != 1:
            raise LostLease(job.id)


def complete(
    conn: psycopg.Connection[Any],
    job: Job,
    worker_id: str,
    *,
    output: dict[str, Any],
    duration_ms: int,
    doc_status: str | None,
    doc_fields: dict[str, Any] | None = None,
    next_jobs: list[NextJob] | None = None,
    extra_writes: Callable[[psycopg.Cursor[dict[str, Any]]], None] | None = None,
) -> None:
    """Atomically: mark job succeeded, apply stage outputs, enqueue next jobs."""
    with tenant_tx(conn, job.tenant_id) as cur:
        cur.execute(
            """UPDATE jobs SET status = 'succeeded', output = %s, error = NULL, finished_at = now(),
                      duration_ms = %s, locked_by = NULL, locked_at = NULL
               WHERE id = %s AND locked_by = %s AND status = 'running'""",
            (json.dumps(output), duration_ms, job.id, worker_id),
        )
        if cur.rowcount != 1:
            raise LostLease(job.id)
        if extra_writes:
            extra_writes(cur)
        if job.document_id and (doc_status or doc_fields):
            _update_document(cur, job.document_id, doc_status, doc_fields or {})
        for nj in next_jobs or []:
            cur.execute(
                """INSERT INTO jobs (id, tenant_id, document_id, type, priority, idempotency_key,
                                     input, versions, traceparent)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (idempotency_key) DO NOTHING""",
                (
                    new_job_id(),
                    job.tenant_id,
                    None if nj.side else job.document_id,
                    nj.type,
                    nj.priority,
                    nj.idempotency_key,
                    json.dumps(nj.input),
                    json.dumps(nj.versions),
                    job.traceparent,
                ),
            )


_ALLOWED_DOC_FIELDS = {
    "page_count",
    "normalized_pdf_key",
    "ir_key",
    "ir_version",
    "language",
    "status_reason",
}


def _update_document(
    cur: psycopg.Cursor[dict[str, Any]], document_id: str, status: str | None, fields: dict[str, Any]
) -> None:
    unknown = set(fields) - _ALLOWED_DOC_FIELDS
    if unknown:
        raise ValueError(f"unknown document fields: {sorted(unknown)}")
    sets = ["updated_at = now()"]
    params: list[Any] = []
    if status:
        sets.append("status = %s")
        params.append(status)
    for k, v in sorted(fields.items()):
        sets.append(f"{k} = %s")  # k is from the allow-list above
        params.append(v)
    params.append(document_id)
    cur.execute(f"UPDATE documents SET {', '.join(sets)} WHERE id = %s", params)  # noqa: S608


def fail(
    conn: psycopg.Connection[Any], job: Job, worker_id: str, err: StageError, *, duration_ms: int
) -> str:
    """Record a failure. Returns the new job status (queued | failed | dead)."""
    retry = err.retryable and job.attempts < job.max_attempts
    if retry:
        new_status = "queued"
    elif err.retryable:
        new_status = "dead"  # retries exhausted
    else:
        new_status = "failed"
    delay = delay_seconds(job.attempts) if retry else 0.0
    with tenant_tx(conn, job.tenant_id) as cur:
        cur.execute(
            """UPDATE jobs SET status = %s, error = %s, finished_at = now(), duration_ms = %s,
                      locked_by = NULL, locked_at = NULL,
                      run_after = now() + make_interval(secs => %s)
               WHERE id = %s AND locked_by = %s AND status = 'running'""",
            (new_status, json.dumps(err.as_json()), duration_ms, delay, job.id, worker_id),
        )
        if cur.rowcount != 1:
            raise LostLease(job.id)
        if err.writes:
            err.writes(cur)
        if job.document_id and not retry:
            _update_document(
                cur,
                job.document_id,
                err.doc_status or "failed_stage",
                {"status_reason": f"{job.type}: {err.code}: {err.message}"[:1000]},
            )
    return new_status


def document_result(conn: psycopg.Connection[Any], document_id: str, tenant_id: str) -> tuple[str, float]:
    """Where a document stands, and the seconds since it was uploaded."""
    with tenant_tx(conn, tenant_id) as cur:
        cur.execute(
            "SELECT status, extract(epoch FROM now() - created_at)::float8 AS age"
            " FROM documents WHERE id = %s",
            (document_id,),
        )
        row = cur.fetchone()
    if row is None:
        raise RuntimeError("no such document")
    return row["status"], row["age"]


def random_worker_suffix() -> str:
    return secrets.token_hex(3)
