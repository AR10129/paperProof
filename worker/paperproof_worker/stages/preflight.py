"""Preflight stage.

M1 scope: prove the pipeline plumbing end to end. Fetch the raw object,
verify it against the uploaded checksum, and mark the document preflighted.
M2 adds qpdf checks, DOCX/image → PDF, page kinds, orientation and rendering.
"""

from __future__ import annotations

from paperproof_worker.blob import sha256_hex
from paperproof_worker.errors import StageError
from paperproof_worker.queue import Job
from paperproof_worker.stages.base import StageContext, StageResult


class PreflightStage:
    name = "preflight"
    version = "1"
    running_status = "preflighting"

    def run(self, job: Job, ctx: StageContext) -> StageResult:
        raw_key = job.input.get("raw_key")
        expected = job.input.get("sha256")
        if not isinstance(raw_key, str) or not isinstance(expected, str):
            raise StageError("bad_input", "job input missing raw_key/sha256", retryable=False)
        try:
            data = ctx.blob.get(raw_key, ctx.max_object_bytes)
        except ValueError as e:
            raise StageError("too_large", str(e), retryable=False, doc_status="failed_limits") from e
        except Exception as e:  # storage hiccup: retry with backoff
            raise StageError("storage_unavailable", f"cannot read raw object: {e}", retryable=True) from e
        actual = sha256_hex(data)
        if actual != expected:
            raise StageError(
                "checksum_mismatch", f"raw object sha256 {actual} != uploaded {expected}", retryable=False
            )
        return StageResult(
            output={"verified_sha256": actual, "bytes": len(data)},
            doc_status="preflighted",
        )
