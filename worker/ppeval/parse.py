"""Parse cases into Document IR with the worker's own preflight and parse code, cached on disk.

Same functions, isolation and limits as the preflight/parse stages; only storage and the queue
are replaced by files. The cache key is (file sha256, parser fingerprint). Failures are recorded
too: a document the pipeline cannot parse counts as a miss, it does not disappear from the eval.
Only a verdict on the document itself (corrupt, encrypted, over a limit) is final; a timeout, a
crash or an unexpected parser error may be the machine's fault, so the next `parse` tries it again.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from paperproof_worker.docproc.preflight import Limits, PreflightFail, run_preflight
from paperproof_worker.docproc.tools import ToolError
from paperproof_worker.isolate import Isolated, IsolationCrash
from paperproof_worker.parse.runner import run_parse
from paperproof_worker.parse.types import ParseFail
from paperproof_worker.parse.versions import parser_fingerprint
from ppeval import paths
from ppeval.cases import Case

MIME = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}


def fp_dir(fingerprint: str) -> str:
    return hashlib.sha256(fingerprint.encode()).hexdigest()[:12]


def ir_path(case: Case, fingerprint: str) -> Path:
    return paths.cache_dir() / "ir" / fp_dir(fingerprint) / f"{case.sha256}.json.gz"


def read_record(path: Path) -> dict[str, Any]:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        rec: dict[str, Any] = json.load(f)
    return rec


def write_record(path: Path, rec: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    # mtime=0 keeps the bytes reproducible for the fixtures committed under evals/ci.
    tmp.write_bytes(gzip.compress(json.dumps(rec, ensure_ascii=False).encode("utf-8"), mtime=0))
    tmp.replace(path)


def parse_case(
    case: Case, parser: str, iso: Isolated, per_page_s: float = 90.0, preflight_s: float = 600.0
) -> dict[str, Any]:
    src = paths.data_dir() / case.file_path
    data = src.read_bytes()
    actual = hashlib.sha256(data).hexdigest()
    if actual != case.sha256:
        raise ValueError(f"{case.doc_id}: file changed on disk (sha256 {actual})")
    rec: dict[str, Any] = {
        "doc_id": case.doc_id,
        "sha256": case.sha256,
        "parser_fingerprint": parser_fingerprint(parser),
        "ir": None,
        "error": None,
    }
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="pp-eval-") as tmp:
        raw = Path(tmp) / "raw.bin"
        raw.write_bytes(data)
        try:
            pre = iso.run(
                run_preflight, str(raw), MIME[src.suffix.lower()], tmp, Limits(), timeout_s=preflight_s
            )
            rec["preflight_s"] = round(time.perf_counter() - t0, 2)
            pages = [
                {
                    "page_no": p.page_no,
                    "width": p.width,
                    "height": p.height,
                    "page_kind": p.page_kind,
                    "blank": p.blank,
                    "rotation": p.rotation,
                    "deskew_angle": p.deskew_angle,
                }
                for p in pre.pages
            ]
            t1 = time.perf_counter()
            args = (str(Path(tmp) / pre.normalized_pdf), pages, parser, case.doc_id, case.sha256)
            timeout_s = 60 + per_page_s * len(pages)
            try:
                rec["ir"] = iso.run(run_parse, *args, pre.normalized_sha256, timeout_s=timeout_s)
            except IsolationCrash:  # like the queue: one more try in a fresh child
                rec["ir"] = iso.run(run_parse, *args, pre.normalized_sha256, timeout_s=timeout_s)
            rec["parse_s"] = round(time.perf_counter() - t1, 2)
        except Exception as e:  # one bad document must not stop the others
            rec["error"] = f"{type(e).__name__}: {e}"[:300]
            final = isinstance(e, PreflightFail | ParseFail) or (
                isinstance(e, ToolError) and e.code != "tool_timeout"
            )
            rec["try_again"] = not final
    return rec


def parse_all(cases: list[Case], parser: str) -> dict[str, int]:
    """Parse every case that has no final record. Safe to stop and rerun."""
    fp = parser_fingerprint(parser)
    iso = Isolated(int(os.environ.get("PP_CHILD_RLIMIT_AS_MB", "6144")), max_tasks=20)
    counts = {"cached": 0, "parsed": 0, "failed": 0}
    try:
        for i, c in enumerate(cases, 1):
            out = ir_path(c, fp)
            if out.exists():
                old = read_record(out)
                if not old.get("try_again"):
                    counts["failed" if old["error"] else "cached"] += 1
                    continue
            t0 = time.perf_counter()
            rec = parse_case(c, parser, iso)
            write_record(out, rec)
            counts["failed" if rec["error"] else "parsed"] += 1
            n = len(rec["ir"]["pages"]) if rec["ir"] else 0
            print(
                f"[{i}/{len(cases)}] {c.doc_id} {n}p {time.perf_counter() - t0:.0f}s {rec['error'] or 'ok'}",
                flush=True,
            )
    finally:
        iso.kill()
    return counts
