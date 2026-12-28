"""classify -> extract -> validate -> score (PIPELINE_CONTRACTS §4, §6-9; ADR-0022, ADR-0024).

Each stage has one job per uploaded file and covers every document found in it. Text work runs in
the isolated child with a deadline: the input is hostile, and a regular expression can be made slow.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict
from typing import Any

import psycopg
from psycopg.types.json import Jsonb
from ulid import ULID

from paperproof_worker import metrics
from paperproof_worker.blob import sha256_hex
from paperproof_worker.classify.model import CLASSIFIER_VERSION
from paperproof_worker.classify.segment import CERTAIN, classify_document
from paperproof_worker.confidence import SCORER_VERSION, decide, load_scorer
from paperproof_worker.errors import StageError
from paperproof_worker.extract.llm_sections import LLMSections
from paperproof_worker.extract.rules import RulesExtractor
from paperproof_worker.extract.types import DOC_TYPES, Candidate, Evidence, Extraction
from paperproof_worker.isolate import IsolationCrash, IsolationTimeout
from paperproof_worker.llm import LLMError
from paperproof_worker.llm.metered import MeteredClient
from paperproof_worker.qa.index import INDEX_VERSION
from paperproof_worker.queue import Job, NextJob
from paperproof_worker.redact import PROMPT_NOTE, redact_ir, restore_extraction
from paperproof_worker.stages.base import StageContext, StageResult, doc_prefix, idempotency_key
from paperproof_worker.validate import RULE_VERSION, Flag, validate
from paperproof_worker.validate.injection import INJECTION_VERSION, suspicious_text

Cursor = psycopg.Cursor[dict[str, Any]]
TIMEOUT_BASE_S, TIMEOUT_PER_PAGE_S = 60.0, 2.0
# The first redaction in a child loads the name finder: 26 s on an idle laptop, over a minute on a busy
# one. That says nothing about the document, which would fail for good.
NAME_FINDER_LOAD_S = 240.0


def need(job: Job, *keys: str) -> list[Any]:
    if not job.document_id and job.type not in ("index", "qa"):  # side jobs have none
        raise StageError("bad_input", f"{job.type} job without document", retryable=False)
    try:
        return [job.input[k] for k in keys]
    except KeyError as e:
        raise StageError("bad_input", f"job input missing {e}", retryable=False) from e


def read_json(ctx: StageContext, key: str, sha: str) -> dict[str, Any]:
    try:
        body = ctx.blob.get(key, ctx.max_object_bytes)
    except Exception as e:
        raise StageError("storage_unavailable", f"cannot read {key}: {e}", retryable=True) from e
    if sha256_hex(body) != sha:
        raise StageError("checksum_mismatch", f"{key} changed since it was written", retryable=False)
    data: dict[str, Any] = json.loads(body)
    return data


def isolated(ctx: StageContext, pages: int, fn: Callable[..., Any], *args: Any, load_s: float = 0) -> Any:
    try:
        return ctx.isolated.run(fn, *args, timeout_s=TIMEOUT_BASE_S + load_s + TIMEOUT_PER_PAGE_S * pages)
    except IsolationTimeout as e:
        raise StageError("text_timeout", str(e), retryable=False, doc_status="failed_limits") from e
    except IsolationCrash as e:
        raise StageError("text_resource_limit", str(e), retryable=True, doc_status="failed_limits") from e


def ir_part(ir: dict[str, Any], start: int, end: int) -> dict[str, Any]:
    """The IR of one document in the file. Page numbers stay those of the file."""
    pages = range(start, end + 1)
    return {
        **ir,
        "pages": [p for p in ir["pages"] if p["page_no"] in pages],
        "blocks": [b for b in ir["blocks"] if b["page_no"] in pages],
        "tables": [t for t in ir["tables"] if any(n in pages for n in t["page_nos"])],
    }


# ---------------------------------------------------------------- classify


def _classify(ir: dict[str, Any]) -> dict[str, Any]:
    labels, parts = classify_document(ir)
    return {
        "labels": {n: (x.label, x.confidence) for n, x in labels.items()},
        "parts": [asdict(p) for p in parts],
    }


def _short(*parts: str) -> str:
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()[:26]


def index_job(doc: str, ir_key: str, ir_sha: str) -> NextJob:
    """Makes the document searchable, beside the extraction."""
    key = idempotency_key("index", INDEX_VERSION, doc, ir_sha, CLASSIFIER_VERSION)
    inp = {"document_id": doc, "ir_key": ir_key, "ir_sha256": ir_sha}
    return NextJob("index", key, inp, {"index": INDEX_VERSION}, side=True)


class ClassifyStage:
    name = "classify"
    version = "1"
    running_status = "classifying"

    def run(self, job: Job, ctx: StageContext) -> StageResult:
        ir_key, ir_sha = need(job, "ir_key", "ir_sha256")
        ir = read_json(ctx, ir_key, ir_sha)
        found = isolated(ctx, len(ir["pages"]), _classify, ir)
        doc, tenant = str(job.document_id), job.tenant_id
        parts = [
            # The same input gives the same ids, so a re-delivered job does not orphan the next one.
            {**p, "id": "sub_" + _short(doc, ir_sha, CLASSIFIER_VERSION, str(p["page_start"]))}
            for p in found["parts"]
        ]

        def write(cur: Cursor) -> None:
            cur.execute(
                "UPDATE pages SET page_label = NULL, page_label_conf = NULL WHERE document_id = %s", (doc,)
            )
            for n, (label, conf) in found["labels"].items():
                cur.execute(
                    """UPDATE pages SET page_label = %s, page_label_conf = %s, updated_at = now()
                       WHERE document_id = %s AND page_no = %s""",
                    (label, conf, doc, n),
                )
            cur.execute(
                "UPDATE documents SET index_status = 'pending' WHERE id = %s AND index_status IS NULL", (doc,)
            )
            ids = [p["id"] for p in parts]
            cur.execute("DELETE FROM sub_documents WHERE document_id = %s AND id <> ALL(%s)", (doc, ids))
            for p in parts:
                cur.execute(
                    """INSERT INTO sub_documents (id, tenant_id, document_id, page_start, page_end, doc_type,
                                                  doc_type_confidence, versions)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING""",
                    (
                        p["id"],
                        tenant,
                        doc,
                        p["page_start"],
                        p["page_end"],
                        p["doc_type"],
                        p["confidence"],
                        Jsonb({"classifier": CLASSIFIER_VERSION}),
                    ),
                )

        versions = ctx.extractor_versions()
        key = idempotency_key(
            "extract",
            ExtractStage.version,
            doc,
            ir_sha,
            CLASSIFIER_VERSION,
            json.dumps(versions, sort_keys=True),
        )
        return StageResult(
            output={"parts": parts, "classifier": CLASSIFIER_VERSION},
            extra_writes=write,
            next_jobs=[
                NextJob("extract", key, {"ir_key": ir_key, "ir_sha256": ir_sha, "parts": parts}, versions),
                index_job(doc, ir_key, ir_sha),
            ],
        )


# ---------------------------------------------------------------- extract


def _dump(ext: Extraction) -> dict[str, Any]:
    return {
        "doc_type": ext.doc_type,
        "fields": {k: asdict(c) for k, c in ext.fields.items()},
        "line_items": ext.line_items,
        "info": ext.info,
        "structure": ext.structure,
    }


def _load(d: dict[str, Any]) -> Extraction:
    fields = {
        k: Candidate(c["value"], c["status"], tuple(Evidence(**e) for e in c["evidence"]), c.get("origin"))
        for k, c in d["fields"].items()
    }
    return Extraction(d["doc_type"], fields, d["line_items"], d["info"], d.get("structure", []))


def _extract_rules(ir: dict[str, Any], parts: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    ex = RulesExtractor()
    return {
        p["id"]: _dump(ex.extract(ir_part(ir, p["page_start"], p["page_end"]), p["doc_type"])) for p in parts
    }


class ExtractStage:
    name = "extract"
    version = "1"
    running_status = "extracting"

    def run(self, job: Job, ctx: StageContext) -> StageResult:
        ir_key, ir_sha, parts = need(job, "ir_key", "ir_sha256", "parts")
        ir = read_json(ctx, ir_key, ir_sha)
        todo = [p for p in parts if p["doc_type"] in DOC_TYPES]
        meter: MeteredClient | None = None
        over_budget: list[str] = []
        if ctx.proc.extractor == "rules":
            results = isolated(ctx, len(ir["pages"]), _extract_rules, ir, todo)
        else:
            meter = ctx.metered_llm()
            results, over_budget = _with_llm(job, ctx, meter, ir, todo)

        raw = {"versions": ctx.extractor_versions(), "results": results, "over_budget": over_budget}
        body = json.dumps(raw, ensure_ascii=False).encode()
        sha = sha256_hex(body)
        key = f"{doc_prefix(job)}/extract/{sha[:12]}/raw.v1.json"
        calls = _log_calls(job, meter)
        try:
            ctx.blob.put(key, body, "application/json")
        except Exception as e:
            raise StageError(
                "storage_unavailable", f"cannot write {key}: {e}", retryable=True, writes=calls
            ) from e
        next_key = idempotency_key(
            "validate", ValidateStage.version, str(job.document_id), ir_sha, sha, RULE_VERSION
        )
        inp = {"ir_key": ir_key, "ir_sha256": ir_sha, "parts": parts, "raw_key": key, "raw_sha256": sha}
        return StageResult(
            output={"raw_key": key, "raw_sha256": sha, "cost_usd": str(meter.spent if meter else 0)},
            extra_writes=calls,
            next_jobs=[NextJob("validate", next_key, inp, {"rules": RULE_VERSION})],
        )


def _with_llm(
    job: Job, ctx: StageContext, meter: MeteredClient, ir: dict[str, Any], todo: list[dict[str, Any]]
) -> tuple[dict[str, Any], list[str]]:
    redact = ctx.policy.redaction
    ex = LLMSections(meter, ctx.backend()[1].model, {"temperature": 0}, PROMPT_NOTE if redact else "")
    results: dict[str, Any] = {}
    over: list[str] = []
    for p in todo:
        part, hidden = ir_part(ir, p["page_start"], p["page_end"]), {}
        if redact:  # if this fails the job fails: nothing is sent unredacted
            part, hidden = isolated(ctx, len(part["pages"]), redact_ir, part, load_s=NAME_FINDER_LOAD_S)
        try:
            ext = ex.extract(part, p["doc_type"])
            results[p["id"]] = _dump(restore_extraction(ext, hidden) if hidden else ext)
        except LLMError as e:
            if e.code == "budget_exceeded":
                over.append(p["id"])  # a later, shorter document may still fit
                continue
            # An outage goes back to the queue with backoff; a refusal would only repeat.
            raise StageError(
                f"llm_{e.code}", e.message[:500], retryable=e.retryable, writes=_log_calls(job, meter)
            ) from e
    return results, over


def _log_calls(job: Job, meter: MeteredClient | None) -> Callable[[Cursor], None] | None:
    """Rows for llm_calls, written even when the stage fails: failed answers were paid for too."""
    if meter is None or not meter.calls:
        return None
    metrics.llm_calls(meter.calls)

    def write(cur: Cursor) -> None:
        for c in meter.calls:
            row = {
                "id": f"llm_{ULID()}",
                "tenant_id": job.tenant_id,
                "document_id": job.document_id,
                "job_id": job.id,
                **c,
                "params": Jsonb(c["params"]),
            }
            names = ", ".join(row)  # the literals above and in MeteredClient
            marks = ", ".join(["%s"] * len(row))
            cur.execute(f"INSERT INTO llm_calls ({names}) VALUES ({marks})", list(row.values()))  # noqa: S608
        cur.execute(
            "UPDATE documents SET cost_usd = cost_usd + %s WHERE id = %s", (meter.spent, job.document_id)
        )

    return write


# ---------------------------------------------------------------- validate


def _validate(ir: dict[str, Any], raw: dict[str, Any], parts: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for p in parts:
        flags: list[Flag] = []
        if p["confidence"] < CERTAIN:
            msg = f"read as {p['doc_type']} with confidence {p['confidence']:.2f}"
            flags.append(Flag("DOC_TYPE_UNCERTAIN", "high", msg))
        if p["id"] in raw["over_budget"]:
            msg = "extraction stopped: the cost limit for this file would be exceeded"
            flags.append(Flag("BUDGET_EXCEEDED", "high", msg))
        part = ir_part(ir, p["page_start"], p["page_end"])
        if talks := suspicious_text(part):
            msg = "the document contains text that addresses a language model; check every value"
            flags.append(Flag("SUSPICIOUS_TEXT", "high", msg, evidence=talks))
        fields: dict[str, Any] = {}
        structure: list[dict[str, Any]] = []
        items: list[dict[str, Any]] = []
        if r := raw["results"].get(p["id"]):
            v = validate(_load(r), part)
            fields, items = {k: asdict(f) for k, f in v.fields.items()}, v.line_items
            flags += v.flags
            structure = r.get("structure", [])
        out[p["id"]] = {
            "fields": fields,
            "line_items": items,
            "flags": [asdict(f) for f in flags],
            "structure": structure,
        }
    return out


class ValidateStage:
    name = "validate"
    version = "1"
    running_status = "validating"

    def run(self, job: Job, ctx: StageContext) -> StageResult:
        ir_key, ir_sha, parts, raw_key, raw_sha = need(
            job, "ir_key", "ir_sha256", "parts", "raw_key", "raw_sha256"
        )
        ir, raw = read_json(ctx, ir_key, ir_sha), read_json(ctx, raw_key, raw_sha)
        results = isolated(ctx, len(ir["pages"]), _validate, ir, raw, parts)
        versions = {
            "classifier": CLASSIFIER_VERSION,
            "validate": RULE_VERSION,
            "injection": INJECTION_VERSION,
            **raw["versions"],
        }
        doc = str(job.document_id)
        body = json.dumps({"versions": versions, "results": results}, ensure_ascii=False).encode()
        sha = sha256_hex(body)
        key = f"{doc_prefix(job)}/validate/{sha[:12]}/validated.v1.json"
        try:
            ctx.blob.put(key, body, "application/json")
        except Exception as e:
            raise StageError("storage_unavailable", f"cannot write {key}: {e}", retryable=True) from e
        next_key = idempotency_key("score", ScoreStage.version, doc, ir_sha, sha, SCORER_VERSION)
        inp = {"ir_key": ir_key, "ir_sha256": ir_sha, "parts": parts, "result_key": key, "result_sha256": sha}

        def write(cur: Cursor) -> None:
            for sub, r in results.items():
                _write_result(cur, job.tenant_id, sub, r, versions)

        return StageResult(
            output={
                "fields": sum(len(r["fields"]) for r in results.values()),
                "flags": sorted({f["code"] for r in results.values() for f in r["flags"]}),
            },
            extra_writes=write,
            next_jobs=[NextJob("score", next_key, inp, {"scorer": SCORER_VERSION})],
        )


def as_json(v: Any) -> Jsonb | None:
    return Jsonb(v) if v is not None else None


def _write_result(cur: Cursor, tenant: str, sub: str, r: dict[str, Any], versions: dict[str, str]) -> None:
    cur.execute("DELETE FROM extractions WHERE sub_document_id = %s", (sub,))
    cur.execute("DELETE FROM line_items WHERE sub_document_id = %s", (sub,))
    cur.execute("DELETE FROM flags WHERE sub_document_id = %s", (sub,))
    for name, f in r["fields"].items():
        cur.execute(
            """INSERT INTO extractions (id, tenant_id, sub_document_id, field, value, raw_value, status,
                                        problems, evidence, origin)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (
                f"ext_{ULID()}",
                tenant,
                sub,
                name,
                as_json(f["value"]),
                as_json(f["raw_value"]),
                f["status"],
                f["problems"],
                Jsonb(f["evidence"]),
                as_json(f["origin"]),
            ),
        )
    for item in r["line_items"]:
        cur.execute(
            "INSERT INTO line_items (sub_document_id, row_no, tenant_id, fields) VALUES (%s, %s, %s, %s)",
            (sub, item["row_no"], tenant, Jsonb({k: v for k, v in item.items() if k != "row_no"})),
        )
    for fl in r["flags"]:
        cur.execute(
            """INSERT INTO flags (id, tenant_id, sub_document_id, code, severity, message, fields, evidence,
                                  rule_version)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (
                f"flg_{ULID()}",
                tenant,
                sub,
                fl["code"],
                fl["severity"],
                fl["message"],
                list(fl["fields"]),
                Jsonb(fl["evidence"]),
                RULE_VERSION,
            ),
        )
    cur.execute(
        """UPDATE sub_documents SET status = 'validated', versions = %s, structure = %s, updated_at = now()
           WHERE id = %s""",
        (Jsonb(versions), Jsonb(r["structure"]), sub),
    )


# ---------------------------------------------------------------- score and route


def _score(
    ir: dict[str, Any], validated: dict[str, Any], parts: list[dict[str, Any]], threshold: float | None
) -> dict[str, Any]:
    scorer = load_scorer()
    out: dict[str, Any] = {}
    for p in parts:
        part_ir = ir_part(ir, p["page_start"], p["page_end"])
        fields, sign_off = decide(
            scorer, p["doc_type"], validated["results"][p["id"]], part_ir, validated["versions"], threshold
        )
        out[p["id"]] = {
            "fields": [asdict(f) for f in fields],
            "sign_off": sign_off,
            "threshold": scorer.threshold(p["doc_type"], threshold),
        }
    return out


class ScoreStage:
    """Confidence per field, then accept or ask a person. One job: routing is a comparison."""

    name = "score"
    version = "1"
    running_status = "scoring"

    def run(self, job: Job, ctx: StageContext) -> StageResult:
        ir_key, ir_sha, parts, key, sha = need(
            job, "ir_key", "ir_sha256", "parts", "result_key", "result_sha256"
        )
        ir, validated = read_json(ctx, ir_key, ir_sha), read_json(ctx, key, sha)
        results = isolated(ctx, len(ir["pages"]), _score, ir, validated, parts, ctx.review_threshold)
        doc = str(job.document_id)

        def write(cur: Cursor) -> None:
            for sub, r in results.items():
                _write_route(cur, sub, r)
            # Decides between needs_review and finalized, and announces the second one.
            cur.execute("SELECT finish_document(%s)", (doc,))

        fields = [f for r in results.values() for f in r["fields"]]
        routed: dict[str, Counter[str]] = {}
        for p in parts:
            if p["id"] in results:
                routed.setdefault(p["doc_type"], Counter()).update(
                    f["route"] for f in results[p["id"]]["fields"]
                )
        return StageResult(
            output={
                "scorer": SCORER_VERSION,
                "auto_accepted": sum(f["route"] == "auto_accepted" for f in fields),
                "needs_review": sum(f["route"] == "needs_review" for f in fields),
                "fields": routed,
                "sign_off": sorted({c for r in results.values() for c in r["sign_off"]}),
            },
            extra_writes=write,
        )


def _write_route(cur: Cursor, sub: str, r: dict[str, Any]) -> None:
    for f in r["fields"]:
        accepted = f["route"] == "auto_accepted"
        cur.execute(
            """UPDATE extractions
                  SET confidence = %s, confidence_features = %s, route = %s, review_reasons = %s,
                      final_value = CASE WHEN %s THEN value END, final_source = %s
                WHERE sub_document_id = %s AND field = %s""",
            (
                f["confidence"],
                Jsonb(f["features"]),
                f["route"],
                f["reasons"],
                accepted,
                "pipeline" if accepted else None,
                sub,
                f["field"],
            ),
        )
    cur.execute(
        """UPDATE sub_documents
              SET status = 'needs_review', sign_off_reasons = %s, versions = versions || %s,
                  updated_at = now()
            WHERE id = %s""",
        (r["sign_off"], Jsonb({"scorer": SCORER_VERSION, "threshold": r["threshold"]}), sub),
    )
