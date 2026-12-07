"""Preflight stage (PIPELINE_CONTRACTS §2): orchestration around docproc.preflight.

Parent: fetch + verify the raw object, run the core in the isolated child,
upload the normalized PDF and page images, upsert `pages`, enqueue parse.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

import psycopg

from paperproof_worker.blob import sha256_hex
from paperproof_worker.docproc.preflight import Limits, PreflightFail, PreflightOutput, run_preflight
from paperproof_worker.docproc.tools import ToolError
from paperproof_worker.errors import StageError
from paperproof_worker.isolate import IsolationCrash, IsolationTimeout
from paperproof_worker.parse.versions import parser_fingerprint
from paperproof_worker.queue import Job, NextJob
from paperproof_worker.stages.base import StageContext, StageResult, doc_prefix, idempotency_key

PARSE_STAGE_VERSION = "1"


class PreflightStage:
    name = "preflight"
    version = "2"
    running_status = "preflighting"

    def run(self, job: Job, ctx: StageContext) -> StageResult:
        raw_key, expected, mime = (job.input.get(k) for k in ("raw_key", "sha256", "mime"))
        if not all(isinstance(v, str) for v in (raw_key, expected, mime)):
            raise StageError("bad_input", "job input missing raw_key/sha256/mime", retryable=False)
        assert isinstance(raw_key, str) and isinstance(expected, str) and isinstance(mime, str)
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

        limits = Limits(max_pages=ctx.proc.max_pages)
        with tempfile.TemporaryDirectory(prefix="pp-preflight-", dir=ctx.proc.scratch_dir) as tmp:
            raw = Path(tmp) / "raw.bin"
            raw.write_bytes(data)
            del data
            out = self._isolated(ctx, str(raw), mime, tmp, limits)
            prefix = f"{doc_prefix(job)}/preflight/v{self.version}"
            norm_key = f"{prefix}/normalized.pdf"
            try:
                ctx.blob.put(norm_key, (Path(tmp) / out.normalized_pdf).read_bytes(), "application/pdf")
                for p in out.pages:
                    ctx.blob.put(
                        f"{prefix}/pages/{p.page_no:04d}.png",
                        (Path(tmp) / p.image_file).read_bytes(),
                        "image/png",
                    )
            except Exception as e:
                raise StageError(
                    "storage_unavailable", f"cannot write preflight outputs: {e}", retryable=True
                ) from e

        pages = [
            {
                "page_no": p.page_no,
                "width": p.width,
                "height": p.height,
                "page_kind": p.page_kind,
                "blank": p.blank,
                "rotation": p.rotation,
                "deskew_angle": p.deskew_angle,
                "image_key": f"{prefix}/pages/{p.page_no:04d}.png",
                "dpi": 200,
            }
            for p in out.pages
        ]
        parser = ctx.proc.parser
        fp = parser_fingerprint(parser)
        next_job = NextJob(
            type="parse",
            # document_id: jobs.idempotency_key is globally unique, and identical
            # normalized bytes are common across documents/tenants (same file, or
            # files differing only in metadata). The key dedupes re-deliveries only.
            idempotency_key=idempotency_key(
                "parse", PARSE_STAGE_VERSION, job.document_id or "", out.normalized_sha256, fp
            ),
            input={
                "normalized_pdf_key": norm_key,
                "normalized_sha256": out.normalized_sha256,
                "source_sha256": expected,
                "parser": parser,
                "pages": pages,
            },
            versions={"parse": PARSE_STAGE_VERSION, "parser": fp},
        )
        kinds: dict[str, int] = {}
        for p in out.pages:
            kinds[p.page_kind] = kinds.get(p.page_kind, 0) + 1
        return StageResult(
            output={
                "verified_sha256": actual,
                "input_kind": out.input_kind,
                "normalized_pdf_key": norm_key,
                "normalized_sha256": out.normalized_sha256,
                "page_count": len(out.pages),
                "page_kinds": kinds,
                "blank_pages": [p.page_no for p in out.pages if p.blank],
                "rotated_pages": [p.page_no for p in out.pages if p.rotation],
                "deskewed_pages": [p.page_no for p in out.pages if p.deskew_angle],
                "notes": out.notes,
            },
            doc_status="preflighted",
            doc_fields={"page_count": len(out.pages), "normalized_pdf_key": norm_key},
            next_jobs=[next_job],
            extra_writes=_pages_upsert(job, out, prefix),
        )

    def _isolated(self, ctx: StageContext, raw: str, mime: str, tmp: str, limits: Limits) -> PreflightOutput:
        try:
            return ctx.isolated.run(
                run_preflight, raw, mime, tmp, limits, timeout_s=ctx.proc.preflight_timeout_s
            )
        except PreflightFail as e:
            raise StageError(e.code, e.message, retryable=False, doc_status=e.doc_status) from e
        except IsolationTimeout as e:
            raise StageError("preflight_timeout", str(e), retryable=False, doc_status="failed_limits") from e
        except IsolationCrash as e:
            raise StageError(
                "preflight_resource_limit", str(e), retryable=False, doc_status="failed_limits"
            ) from e
        except ToolError as e:
            raise StageError(e.code, e.message, retryable=e.code == "tool_timeout") from e


def _pages_upsert(job: Job, out: PreflightOutput, prefix: str) -> Any:
    rows = [
        (
            job.document_id,
            p.page_no,
            job.tenant_id,
            p.width,
            p.height,
            p.rotation,
            p.deskew_angle,
            p.page_kind,
            p.blank,
            p.text_coverage,
            p.image_coverage,
            f"{prefix}/pages/{p.page_no:04d}.png",
        )
        for p in out.pages
    ]

    def write(cur: psycopg.Cursor[dict[str, Any]]) -> None:
        cur.executemany(
            """INSERT INTO pages (document_id, page_no, tenant_id, width, height, rotation, deskew_angle,
                                  page_kind, blank, text_coverage, image_coverage, image_key)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (document_id, page_no) DO UPDATE SET
                 width = EXCLUDED.width, height = EXCLUDED.height, rotation = EXCLUDED.rotation,
                 deskew_angle = EXCLUDED.deskew_angle, page_kind = EXCLUDED.page_kind,
                 blank = EXCLUDED.blank, text_coverage = EXCLUDED.text_coverage,
                 image_coverage = EXCLUDED.image_coverage, image_key = EXCLUDED.image_key,
                 updated_at = now()""",
            rows,
        )
        cur.execute("DELETE FROM pages WHERE document_id = %s AND page_no > %s", (job.document_id, len(rows)))

    return write
