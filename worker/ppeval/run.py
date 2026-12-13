"""Run an extractor over a subset and store the result as evals/runs/<run_id>/."""

from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from paperproof_worker.extract.types import Extraction, Extractor
from paperproof_worker.llm import LLMError, usage
from paperproof_worker.normalize import infer_dayfirst
from ppeval import paths
from ppeval.cases import Case
from ppeval.score import score_clauses, score_document
from ppeval.summary import summarize

# 2: a value that does not parse is wrong or hallucinated, not "not found"
# 3: CUAD clauses, parties and dates; legal forms ("Inc." / "Incorporated") are equal
METRICS_VERSION = "3"
IrLoader = Callable[[Case], dict[str, Any]]


def git_state() -> tuple[str, bool]:
    def git(*args: str) -> str:
        cmd = ["git", "-C", str(paths.repo_root()), *args]
        return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()

    try:
        return git("rev-parse", "HEAD"), bool(git("status", "--porcelain"))
    except (OSError, subprocess.CalledProcessError):
        return "unknown", True


def page_kind(ir: dict[str, Any] | None) -> str | None:
    if ir is None:
        return None
    kinds = {p["page_kind"] for p in ir["pages"] if not p["blank"]}
    return {frozenset({"native_text"}): "native", frozenset({"scanned"}): "scanned"}.get(
        frozenset(kinds), "mixed"
    )


def evaluate_case(case: Case, rec: dict[str, Any], extractor: Extractor) -> dict[str, Any]:
    ir = rec["ir"]
    error, stage = rec["error"], "parse" if rec["error"] else None
    ext: Extraction | None = None
    seconds = None
    info: dict[str, Any] = {}
    doc_type = case.extraction_type
    if doc_type is None:
        raise ValueError(f"{case.doc_id}: {case.doc_type} is not extracted")
    if ir is not None:
        t0 = time.perf_counter()
        try:
            ext = extractor.extract(ir, doc_type)
        except LLMError as e:
            if e.code != "invalid_output":  # an outage or a missing recording is not a wrong answer
                raise
            error, stage = str(e), "extract"
            info = usage(e.responses)  # rejected answers cost money too
        seconds = round(time.perf_counter() - t0, 4)
    dayfirst = infer_dayfirst("\n".join(b["text"] for b in ir["blocks"])) if ir else None
    fields, items = score_document(case.source, case.ground_truth, ext, dayfirst)
    info = ext.info if ext else info
    layout = case.meta.get("layout_id")
    synthetic = case.source == "synthetic"
    return {
        "doc_id": case.doc_id,
        "file_path": case.file_path,
        "slices": {
            "doc_type": doc_type,
            "source": case.source,
            "page_kind": page_kind(ir),
            "degraded": ("yes" if case.meta.get("degradation") else "no") if synthetic else None,
            "layout": layout if synthetic else None,
        },
        "pages": len(ir["pages"]) if ir else None,
        "parse_s": rec.get("parse_s"),
        "extract_s": seconds,
        "cost_usd": info.get("cost_usd") if info else 0.0,
        "info": info,
        "error": error,
        "error_stage": stage,
        "fields": [asdict(f) for f in fields],
        "clauses": [asdict(f) for f in score_clauses(case.source, case.ground_truth, ext)],
        "items": items,
    }


def run_eval(
    cases: list[Case], load_ir: IrLoader, extractor: Extractor, split: str, subset: str
) -> dict[str, Any]:
    from paperproof_worker.llm import MissingRecording

    started = datetime.now(UTC)
    docs: list[dict[str, Any]] = []
    parsers: set[str] = set()
    missing = 0
    for c in cases:
        rec = load_ir(c)
        parsers.add(rec["parser_fingerprint"])
        try:
            docs.append(evaluate_case(c, rec, extractor))
        except MissingRecording:
            missing += 1
    if missing:
        # A score over only the answered documents would not be comparable with any other run.
        raise RuntimeError(f"{missing} of {len(cases)} documents have no recorded LLM response")
    sha, dirty = git_state()
    run_id = f"{started:%Y%m%dT%H%M%SZ}-{extractor.name}-{split}-{subset}"
    return {
        "run_id": run_id,
        "split": split,
        "subset": subset,
        "git_sha": sha,
        "git_dirty": dirty,
        "versions": {
            **extractor.versions(),
            "parser": ", ".join(sorted(parsers)),
            "metrics": METRICS_VERSION,
            "doc_type": "from the label; the classifier is scored by `ppeval classifier`",
        },
        "started_at": started.isoformat(timespec="seconds"),
        "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "summary": summarize(docs),
        "docs": docs,
    }


def save_run(run: dict[str, Any]) -> Path:
    d = paths.runs_dir() / str(run["run_id"])
    d.mkdir(parents=True, exist_ok=False)
    head = {k: v for k, v in run.items() if k != "docs"}
    (d / "run.json").write_text(json.dumps(head, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    with (d / "results.jsonl").open("w", encoding="utf-8", newline="\n") as f:
        for doc in run["docs"]:
            f.write(json.dumps(doc, ensure_ascii=False) + "\n")
    return d


def load_run(ref: str) -> dict[str, Any]:
    """By run id, unique prefix, or `latest`."""
    names = sorted(p.name for p in paths.runs_dir().iterdir() if (p / "run.json").exists())
    hits = names[-1:] if ref == "latest" else [n for n in names if n.startswith(ref)]
    if len(hits) != 1:
        raise FileNotFoundError(f"run {ref!r} matches {len(hits)} runs")
    d = paths.runs_dir() / hits[0]
    run: dict[str, Any] = json.loads((d / "run.json").read_text(encoding="utf-8"))
    run["docs"] = [json.loads(x) for x in (d / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    return run
