"""Stage contract (docs/PIPELINE_CONTRACTS.md).

A stage's run() reads its inputs, may write objects under deterministic keys,
and returns a StageResult. It never writes to Postgres itself: the runner
commits the result, job completion and next jobs in one transaction.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Protocol

from paperproof_worker.blob import BlobStore
from paperproof_worker.queue import Job, NextJob


@dataclass
class StageContext:
    blob: BlobStore
    max_object_bytes: int = 200 * 1024 * 1024


@dataclass
class StageResult:
    output: dict[str, Any]
    doc_status: str | None = None
    doc_fields: dict[str, Any] = field(default_factory=dict)
    next_jobs: list[NextJob] = field(default_factory=list)


class Stage(Protocol):
    name: str
    version: str
    running_status: str  # document status while this stage runs

    def run(self, job: Job, ctx: StageContext) -> StageResult: ...


def idempotency_key(job_type: str, version: str, *inputs: str) -> str:
    """Must match api/internal/queue.IdempotencyKey."""
    payload = "\x00".join([job_type, version, "\x00".join(inputs)])
    return hashlib.sha256(payload.encode()).hexdigest()
