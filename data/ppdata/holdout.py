"""Real-holdout workflow: ingest through the API, pre-label, auto-verify, export verified cases.

Scraped files are untrusted: `ingest` uploads them through the public upload endpoint into a
dedicated holdout tenant, so they pass the same MIME/limit checks and sandboxed parsing as any
user upload, and stores the returned IR next to the file (data/real_holdout/ir/).
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from ppdata import paths
from ppdata.cases import EvalCase
from ppdata.datasets.convert_util import decimal_amount, iso_date
from ppdata.prelabel.base import DATE_FIELDS, MONEY_FIELDS, Labeler, QuotaExhausted, cached_label
from ppdata.sample import ir_path
from ppdata.scrapers.common import Candidate
from ppdata.verify import auto_verify

TERMINAL_FAIL = ("failed", "rejected", "quarantined")
# Document statuses whose IR is final. GET /ir serves whatever IR the document points at,
# including a previous parse while a re-parse is queued, so IR is fetched only after
# the document itself says it is done.
IR_READY = ("parsed", "failed_unsupported_language")


def labels_dir() -> Path:
    return paths.holdout_dir() / "labels"


def label_path(cand_id: str) -> Path:
    return labels_dir() / f"{cand_id.replace(':', '_')}.json"


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- ingest ----------------------------------------------------------------------
RESUMABLE = ("uploaded", "failed_timeout")  # the API has the document; poll it, don't re-upload
RETRY_STATUS = (429, 503)  # per-key rate limit, upload slots busy: wait Retry-After and retry
RETRYABLE_REJECTS = frozenset(f"rejected_{c}" for c in RETRY_STATUS)  # never a verdict on the file


class _Api:
    """Paced API calls (below the key's 120/min limit) that wait out 429/503 and network blips."""

    def __init__(self, http: httpx.Client, min_interval: float, sleep: Any = time.sleep) -> None:
        self.http, self.min_interval, self.sleep, self._last = http, min_interval, sleep, 0.0

    def call(self, method: str, url: str, file: Path | None = None, attempts: int = 8) -> httpx.Response:
        delay = 2.0
        for i in range(attempts):
            wait = self._last + self.min_interval - time.monotonic()
            if wait > 0:
                self.sleep(wait)
            self._last = time.monotonic()
            try:
                if file is not None:
                    with file.open("rb") as fh:  # reopened per attempt
                        files = {"file": (file.name, fh, "application/octet-stream")}
                        r = self.http.request(method, url, files=files)
                else:
                    r = self.http.request(method, url)
            except httpx.TransportError:
                if i == attempts - 1:
                    raise
                self.sleep(delay)
                delay = min(delay * 2, 60)
                continue
            if r.status_code not in RETRY_STATUS or i == attempts - 1:
                return r
            ra = r.headers.get("Retry-After", "")
            self.sleep(min(float(ra), 60.0) if ra.isdigit() else delay)
            delay = min(delay * 2, 60)
        raise AssertionError("unreachable")


def ingest(
    cands: Iterable[Candidate],
    api_url: str,
    api_key: str,
    timeout_s: float = 1800,
    poll_s: float = 5.0,
    client: httpx.Client | None = None,
    max_in_flight: int = 4,
    min_interval: float = 0.6,
    retry_failed: bool = False,
    sleep: Any = time.sleep,
) -> dict[str, str]:
    """Upload each candidate and save {document_id, status, ir} to ir/<cand>.json. Returns statuses.

    At most `max_in_flight` documents are parsing at once, so `timeout_s` measures parsing, not
    time queued behind our own uploads. The document id is saved as soon as the upload returns,
    so an interrupted run resumes polling instead of uploading the same file again. Documents
    the pipeline already failed for good are skipped unless `retry_failed`.
    """
    api = _Api(
        client or httpx.Client(base_url=api_url, headers={"Authorization": f"Bearer {api_key}"}, timeout=120),
        min_interval,
        sleep,
    )
    pending: dict[str, tuple[str, float]] = {}
    statuses: dict[str, str] = {}
    todo: list[Candidate] = []
    for c in cands:
        out = ir_path(c.cand_id)
        rec = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
        st = str(rec.get("status", ""))
        if rec.get("ir"):
            statuses[c.cand_id] = "done"
        elif rec.get("document_id") and st in RESUMABLE:
            pending[c.cand_id] = (rec["document_id"], time.monotonic())
        elif st.startswith(TERMINAL_FAIL) and st not in RETRYABLE_REJECTS and not retry_failed:
            statuses[c.cand_id] = st
        else:
            todo.append(c)
    todo.reverse()  # pop() from the end keeps the original order
    while todo or pending:
        while todo and len(pending) < max_in_flight:
            c = todo.pop()
            try:
                r = api.call("POST", "/v1/documents", file=paths.resolve(c.file_path))
                doc_id = r.json()["document"]["id"] if r.status_code < 400 else None
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
                _save_ir(c.cand_id, {"document_id": None, "status": "upload_error", "error": repr(e)[:500]})
                statuses[c.cand_id] = "upload_error"
                continue
            if doc_id is None:
                st = f"rejected_{r.status_code}"
                _save_ir(c.cand_id, {"document_id": None, "status": st, "error": r.text[:500]})
                statuses[c.cand_id] = st
                continue
            _save_ir(c.cand_id, {"document_id": doc_id, "status": "uploaded"})
            pending[c.cand_id] = (doc_id, time.monotonic())
        for cand_id, (doc_id, t0) in list(pending.items()):
            st, reason = "", None
            try:
                r = api.call("GET", f"/v1/documents/{doc_id}")
                if r.status_code == 200:
                    doc = r.json()["document"]
                    st, reason = str(doc.get("status", "")), doc.get("status_reason")
                if st in IR_READY:
                    ir = api.call("GET", f"/v1/documents/{doc_id}/ir")
                    if ir.status_code == 200:
                        _save_ir(cand_id, {"document_id": doc_id, "status": "parsed", "ir": ir.json()})
                        statuses[cand_id] = "parsed"
                        del pending[cand_id]
                        continue
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                pass  # transient (API restarting, proxy 502, ...): try again next round
            if st.startswith(TERMINAL_FAIL) or time.monotonic() - t0 > timeout_s:
                st = st if st.startswith(TERMINAL_FAIL) else "failed_timeout"
                _save_ir(cand_id, {"document_id": doc_id, "status": st, "reason": reason})
                statuses[cand_id] = st
                del pending[cand_id]
        if pending:
            sleep(poll_s)
    return statuses


def _save_ir(cand_id: str, rec: dict[str, Any]) -> None:
    p = ir_path(cand_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({**rec, "saved_at": now()}, ensure_ascii=False), encoding="utf-8")


def page_texts(cand_id: str) -> list[str]:
    rec = json.loads(ir_path(cand_id).read_text(encoding="utf-8"))
    ir = rec["ir"]
    texts = ["" for _ in ir.get("pages", [])]
    for b in sorted(ir.get("blocks", []), key=lambda b: (b["page_no"], b.get("reading_order", 0))):
        if 1 <= b["page_no"] <= len(texts):
            texts[b["page_no"] - 1] += b.get("text", "") + "\n"
    return texts


# --- pre-label + auto-verify -------------------------------------------------------
def prelabel(docs: list[dict[str, Any]], labeler: Labeler, second: Labeler | None = None) -> dict[str, Any]:
    """Pre-label + auto-verify each doc that has IR and no label yet. Resumable: a doc's label is
    written as soon as it is done, and a used-up quota stops the run without losing any."""
    done = skipped = 0
    for i, d in enumerate(docs):
        out = label_path(d["cand_id"])
        if out.exists() or not ir_path(d["cand_id"]).exists():
            skipped += 1
            continue
        rec = json.loads(ir_path(d["cand_id"]).read_text(encoding="utf-8"))
        if not rec.get("ir"):
            skipped += 1
            continue
        pdf = paths.resolve(d["file_path"]).read_bytes()
        texts = page_texts(d["cand_id"])
        try:
            res = cached_label(labeler, pdf, "application/pdf", d["category"], texts)
        except QuotaExhausted as e:
            return {"labeled": done, "skipped": skipped, "remaining": len(docs) - i, "stopped": str(e)}
        label: dict[str, Any] = {
            "cand_id": d["cand_id"],
            "category": d["category"],
            "doc_type": res.doc_type,
            "labeler": {
                "name": res.labeler,
                "model": res.model,
                "model_version": res.model_version,
                "prompt_version": res.prompt_version,
                "usage": res.usage,
            },
            "fields": res.fields,
            "line_items": res.line_items,
            "created_at": now(),
            "verified_by": None,
            "verified_at": None,
        }
        sec = None
        if second is not None:
            try:
                r2 = cached_label(second, pdf, "application/pdf", d["category"], texts)
            except QuotaExhausted as e:
                return {"labeled": done, "skipped": skipped, "remaining": len(docs) - i, "stopped": str(e)}
            sec = {"fields": r2.fields}
            label["second_labeler"] = {
                "name": r2.labeler,
                "model": r2.model,
                "model_version": r2.model_version,
            }
        auto_verify(label, texts, sec)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(label, indent=1, ensure_ascii=False), encoding="utf-8")
        done += 1
    return {"labeled": done, "skipped": skipped, "remaining": 0}


# --- verified labels -> eval cases ---------------------------------------------------
def _gt_value(name: str, value: str, currency: str | None) -> Any:
    if name in MONEY_FIELDS:
        amt = decimal_amount(value)
        return {"amount": amt, "currency": currency} if amt else None
    if name in DATE_FIELDS:
        return iso_date(value, dayfirst=False)
    return value.strip() or None


CURRENCY_SYMBOLS = {"$": "USD", "US$": "USD", "€": "EUR", "£": "GBP"}  # FCC/UCSF are US documents


def iso_currency(raw: str) -> str | None:
    v = raw.strip()
    v = CURRENCY_SYMBOLS.get(v, v).upper()
    return v if re.fullmatch(r"[A-Z]{3}", v) else None


def label_to_ground_truth(label: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Owner-verified values only. Fields the owner marked absent are omitted (absence is GT)."""
    vals: dict[str, list[str]] = {}
    for f in label["fields"]:
        v = f.get("verified") or {}
        if v.get("action") in ("accept", "correct") and v.get("value"):
            vals.setdefault(f["name"], []).append(v["value"])
    for extra in label.get("added_fields", []):
        vals.setdefault(extra["name"], []).append(extra["value"])
    doc_type = label.get("verified_doc_type") or label["doc_type"]
    currency = iso_currency((vals.get("currency") or [""])[0])
    gt: dict[str, Any] = {}
    if doc_type == "contract":
        if vals.get("party"):
            gt["parties"] = vals["party"]
        for name in ("title", "effective_date", "expiration_date", "governing_law", "term"):
            if name in vals and (g := _gt_value(name, vals[name][0], None)) is not None:
                gt[name] = g
        return "contract", gt
    for name, vs in vals.items():
        if name in ("party", "currency"):  # currency: set below, only as a valid ISO 4217 code
            continue
        g = _gt_value(name, vs[0], currency)
        if g is not None:
            gt[name] = g
    if currency:
        gt["currency"] = currency
    return ("purchase_order" if doc_type == "purchase_order" else "invoice"), gt


def verified_cases(manifest_docs: list[dict[str, Any]]) -> list[EvalCase]:
    out = []
    for d in manifest_docs:
        p = label_path(d["cand_id"])
        if not p.exists():
            continue
        label = json.loads(p.read_text(encoding="utf-8"))
        if not label.get("verified_at") or label.get("unusable"):
            continue
        doc_type, gt = label_to_ground_truth(label)
        source = f"{d['source']}_holdout"
        out.append(
            EvalCase(
                doc_id=f"{source}:{d['cand_id'].split(':', 1)[1]}",
                source=source,
                doc_type=doc_type,  # type: ignore[arg-type]
                file_path=d["file_path"],
                sha256=d["sha256"],
                ground_truth=gt,
                gt_quality="verified",
                split="real_holdout",
                meta={
                    "group": d["group"],
                    "published": d["published"],
                    "category": d["category"],
                    "verified_by": label["verified_by"],
                    "verified_at": label["verified_at"],
                    "labeler": label["labeler"]["model"],
                    "license": "public record; see manifest terms",
                },
            )
        )
    return out


def correction_report(manifest_docs: list[dict[str, Any]]) -> dict[str, Any]:
    """How good the pre-labeler was: share of verified fields the owner had to correct or remove."""
    fields = corrected = absent = added = docs = 0
    for d in manifest_docs:
        p = label_path(d["cand_id"])
        if not p.exists():
            continue
        label = json.loads(p.read_text(encoding="utf-8"))
        if not label.get("verified_at"):
            continue
        docs += 1
        for f in label["fields"]:
            act = (f.get("verified") or {}).get("action")
            if act:
                fields += 1
                corrected += act == "correct"
                absent += act == "absent"
        added += len(label.get("added_fields", []))
    return {
        "verified_docs": docs,
        "fields_reviewed": fields,
        "corrected": corrected,
        "removed_as_absent": absent,
        "added_missing": added,
        "prelabel_field_accuracy": round(1 - (corrected + absent) / fields, 4) if fields else None,
    }
