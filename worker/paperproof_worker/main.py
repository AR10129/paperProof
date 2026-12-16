"""Worker entry point: claim → run stage → commit, forever."""

from __future__ import annotations

import json
import logging
import signal
import sys
import threading
import time
from dataclasses import replace
from types import FrameType
from typing import Any

import psycopg
from opentelemetry.trace import Status, StatusCode

from paperproof_worker import metrics, queue, telemetry
from paperproof_worker.blob import BlobStore
from paperproof_worker.config import Config
from paperproof_worker.errors import LostLease, StageError
from paperproof_worker.isolate import Isolated
from paperproof_worker.lockdown import hide_secrets
from paperproof_worker.stages import REGISTRY
from paperproof_worker.stages.base import Policy, StageContext

log = logging.getLogger("paperproof.worker")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out: dict[str, Any] = {
            "time": self.formatTime(record),
            "level": record.levelname,
            "msg": record.getMessage(),
            "service": "worker",
        }
        extra = getattr(record, "fields", None)
        if isinstance(extra, dict):
            out.update(extra)
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


class Heartbeat:
    """Extends the job lease from a separate connection while a stage runs."""

    def __init__(self, cfg: Config, job: queue.Job):
        self.cfg, self.job = cfg, job
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self.lost = False

    def _loop(self) -> None:
        try:
            with psycopg.connect(self.cfg.database_url, autocommit=True) as conn:
                while not self._stop.wait(self.cfg.heartbeat_interval_s):
                    queue.heartbeat(conn, self.job, self.cfg.worker_id)
        except LostLease:
            self.lost = True
        except Exception:
            log.exception("heartbeat failed", extra={"fields": {"job_id": self.job.id}})

    def __enter__(self) -> Heartbeat:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=5)


class Worker:
    def __init__(self, cfg: Config, blob: BlobStore):
        self.cfg = cfg
        self.ctx = StageContext(
            blob=blob,
            proc=cfg.proc,
            isolated=Isolated(rlimit_as_mb=cfg.rlimit_as_mb),
            backends=cfg.llm_backends(),
        )
        self.stopping = threading.Event()
        unknown = set(cfg.job_types) - set(REGISTRY)
        if unknown:
            raise RuntimeError(f"no stage for job types: {sorted(unknown)}")

    def process(self, conn: psycopg.Connection[Any], job: queue.Job) -> None:
        stage = REGISTRY[job.type]
        fields = {
            "job_id": job.id,
            "job_type": job.type,
            "document_id": job.document_id,
            "attempt": job.attempts,
        }
        parent = telemetry.context_from_traceparent(job.traceparent)
        with telemetry.tracer().start_as_current_span(
            f"job.{job.type}",
            context=parent,
            attributes={
                "pp.job_id": job.id,
                "pp.document_id": job.document_id or "",
                "pp.tenant_id": job.tenant_id,
                "pp.attempt": job.attempts,
                "pp.stage_version": stage.version,
            },
        ) as span:
            start = time.monotonic()
            try:
                if stage.running_status:
                    queue.set_document_status(conn, job, self.cfg.worker_id, stage.running_status)
                ctx = self.ctx
                if job.type in ("classify", "extract") and ctx.proc.extractor == "llm":
                    ctx = replace(ctx, policy=Policy(*queue.llm_policy(conn, job)))
                if job.type == "score":
                    ctx = replace(ctx, review_threshold=queue.review_threshold(conn, job))
                if job.type in ("index", "qa", "retention"):
                    ctx = replace(ctx, db=lambda: queue.tenant_tx(conn, job.tenant_id))
                with Heartbeat(self.cfg, job) as hb:
                    result = stage.run(job, ctx)
                if hb.lost:
                    raise LostLease(job.id)
                ms = int((time.monotonic() - start) * 1000)
                queue.complete(
                    conn,
                    job,
                    self.cfg.worker_id,
                    output=result.output,
                    duration_ms=ms,
                    doc_status=result.doc_status,
                    doc_fields=result.doc_fields,
                    next_jobs=result.next_jobs,
                    extra_writes=result.extra_writes,
                )
                log.info("job succeeded", extra={"fields": {**fields, "duration_ms": ms}})
                last = not any(not n.side for n in result.next_jobs)
                self._count(conn, job, "succeeded", ms, last, result.output)
            except LostLease:
                span.set_status(Status(StatusCode.ERROR, "lost lease"))
                log.warning("lost lease; result discarded", extra={"fields": fields})
            except Exception as e:
                err = (
                    e
                    if isinstance(e, StageError)
                    else StageError("unexpected", f"{type(e).__name__}: {e}"[:500], retryable=True)
                )
                span.record_exception(e)
                span.set_status(Status(StatusCode.ERROR, err.code))
                ms = int((time.monotonic() - start) * 1000)
                try:
                    new_status = queue.fail(conn, job, self.cfg.worker_id, err, duration_ms=ms)
                except LostLease:
                    log.warning("lost lease while recording failure", extra={"fields": fields})
                    return
                log.warning(
                    "job failed",
                    exc_info=not isinstance(e, StageError),
                    extra={"fields": {**fields, **err.as_json(), "new_status": new_status}},
                )
                outcome = "retried" if new_status == "queued" else new_status
                self._count(conn, job, outcome, ms, last=outcome != "retried")

    def _count(
        self,
        conn: psycopg.Connection[Any],
        job: queue.Job,
        outcome: str,
        ms: int,
        last: bool,
        output: dict[str, Any] | None = None,
    ) -> None:
        """The job is committed: a number that cannot be counted must not stop the worker."""
        try:
            metrics.job_done(job.type, outcome, ms / 1000, output)
            if last and job.document_id:
                metrics.document_done(*queue.document_result(conn, job.document_id, job.tenant_id))
        except Exception:
            log.exception("job not counted", extra={"fields": {"job_id": job.id}})

    def run(self) -> None:
        with (
            # autocommit: each queue transaction() block is a real top-level transaction.
            psycopg.connect(self.cfg.database_url, autocommit=True) as conn,
            psycopg.connect(self.cfg.database_url, autocommit=True) as listen_conn,
        ):
            listen_conn.execute("LISTEN jobs_queued")
            last_reap = last_expiry = float("-inf")
            log.info(
                "worker started",
                extra={"fields": {"worker_id": self.cfg.worker_id, "job_types": list(self.cfg.job_types)}},
            )
            while not self.stopping.is_set():
                if time.monotonic() - last_reap > self.cfg.reap_interval_s:
                    n = queue.reap(conn)
                    if n:
                        metrics.expired.add(n)
                        log.warning("re-queued expired jobs", extra={"fields": {"count": n}})
                    last_reap = time.monotonic()
                due = time.monotonic() - last_expiry > self.cfg.expiry_interval_s
                if due and "retention" in self.cfg.job_types:
                    n = queue.expire_documents(conn)
                    if n:
                        log.info("documents past their retention period", extra={"fields": {"count": n}})
                    last_expiry = time.monotonic()
                job = queue.claim(conn, self.cfg.worker_id, self.cfg.job_types)
                if job:
                    self.process(conn, job)
                    continue
                # Idle: wait for a NOTIFY or the poll interval, whichever first.
                for _ in listen_conn.notifies(timeout=self.cfg.poll_interval_s, stop_after=1):
                    pass
        log.info("worker stopped")


def main() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    cfg = Config.from_env()
    hide_secrets()
    provider = telemetry.setup(export=cfg.otlp_enabled)
    meters = metrics.setup(cfg.worker_id) if cfg.otlp_enabled else None
    metrics.start_at_zero(cfg.job_types)
    worker = Worker(cfg, BlobStore(cfg.s3_endpoint, cfg.s3_access_key, cfg.s3_secret_key, cfg.s3_bucket))

    def _stop(signum: int, _frame: FrameType | None) -> None:
        log.info("signal received; finishing current job", extra={"fields": {"signal": signum}})
        worker.stopping.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    try:
        worker.run()
    finally:
        worker.ctx.isolated.kill()
        provider.shutdown()
        if meters:
            meters.shutdown()


if __name__ == "__main__":
    main()
