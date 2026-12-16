"""Parse stage (PIPELINE_CONTRACTS §3): normalized PDF -> Document IR v1.

Parent: fetch the normalized PDF, run the parser in the isolated child, store
the IR, apply the language gate (EDGE_CASES #20), enqueue classify.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path
from typing import Any

from paperproof_worker.blob import sha256_hex
from paperproof_worker.classify.model import CLASSIFIER_VERSION
from paperproof_worker.docproc.tools import ToolError
from paperproof_worker.errors import StageError
from paperproof_worker.isolate import IsolationCrash, IsolationTimeout
from paperproof_worker.parse.runner import run_parse
from paperproof_worker.parse.types import ParseFail
from paperproof_worker.parse.versions import parser_fingerprint
from paperproof_worker.queue import Job, NextJob
from paperproof_worker.stages.base import StageContext, StageResult, doc_prefix, idempotency_key

MIN_LANG_CONFIDENCE = 0.5

log = logging.getLogger(__name__)


class ParseStage:
    name = "parse"
    version = "1"
    running_status = "parsing"

    def run(self, job: Job, ctx: StageContext) -> StageResult:
        inp = job.input
        try:
            norm_key = str(inp["normalized_pdf_key"])
            norm_sha = str(inp["normalized_sha256"])
            source_sha = str(inp["source_sha256"])
            parser = str(inp.get("parser") or ctx.proc.parser)
            pages: list[dict[str, Any]] = list(inp["pages"])
        except (KeyError, TypeError) as e:
            raise StageError("bad_input", f"job input missing {e}", retryable=False) from e
        if not job.document_id:
            raise StageError("bad_input", "parse job without document", retryable=False)

        try:
            pdf = ctx.blob.get(norm_key, ctx.max_object_bytes)
        except Exception as e:
            raise StageError("storage_unavailable", f"cannot read normalized PDF: {e}", retryable=True) from e
        if sha256_hex(pdf) != norm_sha:
            raise StageError("checksum_mismatch", "normalized PDF changed since preflight", retryable=False)

        timeout = min(
            ctx.proc.parse_timeout_max_s,
            ctx.proc.parse_timeout_base_s + ctx.proc.parse_timeout_per_page_s * len(pages),
        )
        with tempfile.TemporaryDirectory(prefix="pp-parse-", dir=ctx.proc.scratch_dir) as tmp:
            path = Path(tmp) / "normalized.pdf"
            path.write_bytes(pdf)
            del pdf
            try:
                ir = ctx.isolated.run(
                    run_parse,
                    str(path),
                    pages,
                    parser,
                    job.document_id,
                    source_sha,
                    norm_sha,
                    timeout_s=timeout,
                )
            except ParseFail as e:
                raise StageError(e.code, e.message, retryable=False, doc_status=e.doc_status) from e
            except IsolationTimeout as e:
                raise StageError("parse_timeout", str(e), retryable=False, doc_status="failed_limits") from e
            except IsolationCrash as e:
                # Retryable: the child was replaced, and the memory may have been used up by
                # earlier documents. A document that is really too big ends as failed_limits.
                raise StageError(
                    "parse_resource_limit", str(e), retryable=True, doc_status="failed_limits"
                ) from e
            except ToolError as e:
                raise StageError(e.code, e.message, retryable=e.code == "tool_timeout") from e

        fp = parser_fingerprint(parser)
        # Preflight keyed this job with its own worker's fingerprint. A worker with a
        # different parser config (rolling change) still parses with its own and stores
        # the IR under its own fingerprint; record both so the job never misdescribes it.
        enqueued_fp = str(job.versions.get("parser") or "")
        if enqueued_fp and enqueued_fp != fp:
            log.warning(
                "parser fingerprint differs from the one this job was enqueued with",
                extra={"fields": {"enqueued": enqueued_fp, "fingerprint": fp, "doc": job.document_id}},
            )
        ir_key = f"{doc_prefix(job)}/parse/{sha256_hex(fp.encode())[:12]}/ir.v1.json"
        body = json.dumps(ir, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        try:
            ctx.blob.put(ir_key, body, "application/json")
        except Exception as e:
            raise StageError("storage_unavailable", f"cannot write IR: {e}", retryable=True) from e

        lang = ir["language"]
        status, reason = "parsed", None
        if (
            lang["code"] not in ctx.proc.supported_languages
            and lang["code"] != "und"
            and lang["confidence"] >= MIN_LANG_CONFIDENCE
        ):
            status = "failed_unsupported_language"
            reason = (
                f"parse: unsupported_language: detected '{lang['code']}' "
                f"(confidence {lang['confidence']:.2f}); supported: {', '.join(ctx.proc.supported_languages)}"
            )
        fields: dict[str, Any] = {"ir_key": ir_key, "ir_version": ir["ir_version"], "language": lang["code"]}
        if reason:
            fields["status_reason"] = reason
        ir_sha = sha256_hex(body)
        classify = NextJob(
            "classify",
            idempotency_key("classify", "1", job.document_id, ir_sha, CLASSIFIER_VERSION),
            {"ir_key": ir_key, "ir_sha256": ir_sha},
            {"classifier": CLASSIFIER_VERSION},
        )
        return StageResult(
            next_jobs=[classify] if status == "parsed" else [],
            output={
                "ir_key": ir_key,
                "ir_sha256": ir_sha,
                "parser": ir["parser"],
                "parser_fingerprint": fp,
                "enqueued_parser_fingerprint": enqueued_fp or None,
                "language": lang,
                "pages": len(ir["pages"]),
                "blocks": len(ir["blocks"]),
                "tables": len(ir["tables"]),
                "ocr_pages": [p["page_no"] for p in ir["pages"] if p["ocr_used"]],
            },
            doc_status=status,
            doc_fields=fields,
        )
