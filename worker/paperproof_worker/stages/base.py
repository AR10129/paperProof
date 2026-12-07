"""Stage contract (docs/PIPELINE_CONTRACTS.md).

A stage's run() reads its inputs, may write objects under deterministic keys,
and returns a StageResult. It never writes to Postgres itself: the runner
commits the result, job completion and next jobs in one transaction.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import psycopg

from paperproof_worker.blob import BlobStore
from paperproof_worker.isolate import Isolated
from paperproof_worker.queue import Job, NextJob


@dataclass(frozen=True)
class ProcessingConfig:
    parser: str = "docling"
    max_pages: int = 500
    preflight_timeout_s: float = 600
    parse_timeout_base_s: float = 120
    parse_timeout_per_page_s: float = 30
    parse_timeout_max_s: float = 3600
    supported_languages: tuple[str, ...] = ("en",)
    scratch_dir: str | None = None  # None: system temp (the /tmp tmpfs in the container)


@dataclass
class StageContext:
    blob: BlobStore
    max_object_bytes: int = 200 * 1024 * 1024
    proc: ProcessingConfig = field(default_factory=ProcessingConfig)
    isolated: Isolated = field(default_factory=Isolated)


ExtraWrites = Callable[[psycopg.Cursor[dict[str, Any]]], None]


@dataclass
class StageResult:
    output: dict[str, Any]
    doc_status: str | None = None
    doc_fields: dict[str, Any] = field(default_factory=dict)
    next_jobs: list[NextJob] = field(default_factory=list)
    extra_writes: ExtraWrites | None = None  # runs inside the completion transaction


class Stage(Protocol):
    name: str
    version: str
    running_status: str  # document status while this stage runs

    def run(self, job: Job, ctx: StageContext) -> StageResult: ...


def idempotency_key(job_type: str, version: str, *inputs: str) -> str:
    """Must match api/internal/queue.IdempotencyKey."""
    payload = "\x00".join([job_type, version, "\x00".join(inputs)])
    return hashlib.sha256(payload.encode()).hexdigest()


def doc_prefix(job: Job) -> str:
    return f"tenant/{job.tenant_id}/documents/{job.document_id}"
