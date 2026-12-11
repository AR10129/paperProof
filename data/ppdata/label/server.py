"""Owner verification tool (spec §5.3 step 3): `ppdata holdout label` on 127.0.0.1.

Shows each document's page image with the pre-label's evidence highlighted (the IR block that
best matches the quote), disputed fields first. Keyboard: a accept · e edit · n not present ·
j/k next/prev field · ] next document. Writes `verified` per field and `verified_by` /
`verified_at` on the label when every field is decided. Will become the review UI's labeling
mode once that UI exists (M7).
"""

from __future__ import annotations

import json
import os
import re
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import pymupdf

from ppdata import paths
from ppdata.holdout import label_path, labels_dir, now
from ppdata.prelabel.base import CONTRACT_FIELDS, INVOICE_FIELDS
from ppdata.sample import ir_path
from ppdata.scrapers.common import load_candidates
from ppdata.verify import norm_text, quote_in_page

STATIC = Path(__file__).parent / "static"
CAND_RE = re.compile(r"^[a-z]+_[A-Za-z0-9\-]+$")
_SAVE_LOCK = threading.Lock()  # one writer at a time: POSTs are load -> modify -> save


class BadRequest(Exception):
    pass


def _manifest_docs() -> dict[str, dict[str, Any]]:
    p = paths.holdout_dir() / "manifest.json"
    docs = json.loads(p.read_text(encoding="utf-8"))["docs"] if p.exists() else []
    return {d["cand_id"].replace(":", "_"): d for d in docs}


def _load_label(key: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((labels_dir() / f"{key}.json").read_text(encoding="utf-8"))
    return data


def _save_label(label: dict[str, Any]) -> None:
    p = label_path(label["cand_id"])
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(label, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def refresh_verified(label: dict[str, Any], verifier: str) -> None:
    """Derive verified_by/verified_at from the current decisions, so undoing one un-verifies."""
    done = label.get("unusable") or all(f.get("verified") for f in label["fields"])
    if done:
        label["verified_by"], label["verified_at"] = verifier, label.get("verified_at") or now()
    else:
        label["verified_by"], label["verified_at"] = None, None


def queue() -> list[dict[str, Any]]:
    items = []
    for p in sorted(labels_dir().glob("*.json")) if labels_dir().exists() else []:
        lab = json.loads(p.read_text(encoding="utf-8"))
        pending = sum(1 for f in lab["fields"] if not f.get("verified"))
        items.append(
            {
                "key": p.stem,
                "cand_id": lab["cand_id"],
                "category": lab["category"],
                "doc_type": lab["doc_type"],
                "fields": len(lab["fields"]),
                "pending": pending,
                "disputed": sum(1 for f in lab["fields"] if f.get("status") == "disputed"),
                "verified_at": lab.get("verified_at"),
                "unusable": lab.get("unusable", False),
            }
        )
    items.sort(key=lambda i: (i["verified_at"] is not None or i["unusable"], -i["disputed"], i["key"]))
    return items


def evidence_boxes(ir: dict[str, Any], quote: str, page: int | None) -> list[dict[str, Any]]:
    """Bounding boxes (IR page coordinates) of the block(s) best matching the quote."""
    if not quote:
        return []
    blocks = [b for b in ir.get("blocks", []) if page is None or b["page_no"] == page]
    scored = sorted(
        ((quote_in_page(quote, b.get("text", "")), b) for b in blocks), key=lambda t: t[0], reverse=True
    )
    if not scored or scored[0][0] < 70:
        return []
    best = scored[0][1]
    q = norm_text(quote)
    spans = [s for s in best.get("spans", []) if norm_text(s.get("text", "")) and norm_text(s["text"]) in q]
    targets = spans or [best]
    return [{"page": best["page_no"], "bbox": t["bbox"]} for t in targets if t.get("bbox")]


def _pdf_path(key: str) -> Path | None:
    """The document's file: from manifest.json, else from the candidates (re-sampled away)."""
    d = _manifest_docs().get(key)
    if d is None:
        c = next((c for c in load_candidates().values() if c.cand_id.replace(":", "_") == key), None)
        return paths.resolve(c.file_path) if c else None
    return paths.resolve(d["file_path"])


def render_page(key: str, page_no: int, dpi: int = 110) -> bytes | None:
    pdf = _pdf_path(key)
    if pdf is None or not pdf.exists():
        return None
    with pymupdf.open(pdf) as doc:
        if not 1 <= page_no <= doc.page_count:
            return None
        png: bytes = doc[page_no - 1].get_pixmap(dpi=dpi).tobytes("png")
        return png


class Handler(BaseHTTPRequestHandler):
    server_version = "ppdata-label"
    verifier = os.environ.get("PP_LABELER_NAME", "owner")

    def log_message(self, fmt: str, *args: Any) -> None:  # quieter
        pass

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj: Any, status: int = 200) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode(), "application/json")

    def _key(self, raw: str) -> str | None:
        key = unquote(raw)
        return key if CAND_RE.match(key) and (labels_dir() / f"{key}.json").exists() else None

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/":
            self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/queue":
            self._json(queue())
        elif m := re.fullmatch(r"/api/doc/([^/]+)", path):
            key = self._key(m.group(1))
            if key is None:
                return self._json({"error": "not found"}, 404)
            label = _load_label(key)
            ir = json.loads(ir_path(label["cand_id"]).read_text(encoding="utf-8"))["ir"]
            for f in label["fields"]:
                f["boxes"] = evidence_boxes(ir, f.get("quote", ""), f.get("page"))
            pages = [
                {"page_no": p["page_no"], "width": p["width"], "height": p["height"]} for p in ir["pages"]
            ]
            names = INVOICE_FIELDS if label["doc_type"] != "contract" else CONTRACT_FIELDS
            self._json({"key": key, "label": label, "pages": pages, "field_names": list(names)})
        elif m := re.fullmatch(r"/api/page/([^/]+)/(\d+)\.png", path):
            key = self._key(m.group(1))
            if key is None:
                return self._json({"error": "not found"}, 404)
            png = render_page(key, int(m.group(2)))
            if png is None:
                return self._json({"error": "not found"}, 404)
            self._send(200, png, "image/png")
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        # Same-origin only: the tool binds to localhost; reject cross-site form posts.
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            return self._json({"error": "json only"}, HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
        m = re.fullmatch(r"/api/doc/([^/]+)/(field|add|doc)", urlsplit(self.path).path)
        key = self._key(m.group(1)) if m else None
        if m is None or key is None:
            return self._json({"error": "not found"}, 404)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(min(max(length, 0), 1 << 20)) or b"{}")
            if not isinstance(body, dict):
                raise BadRequest("body must be a JSON object")
            with _SAVE_LOCK:
                label = _load_label(key)
                self._apply(label, m.group(2), body)
                refresh_verified(label, self.verifier)
                _save_label(label)
        except (BadRequest, ValueError) as e:
            return self._json({"error": f"bad request: {e}"}, 400)
        self._json({"ok": True, "verified_at": label.get("verified_at")})

    def _apply(self, label: dict[str, Any], kind: str, body: dict[str, Any]) -> None:
        if kind == "field":
            idx, action = body.get("index"), body.get("action")
            if not isinstance(idx, int) or isinstance(idx, bool) or not 0 <= idx < len(label["fields"]):
                raise BadRequest("index")
            if action not in ("accept", "correct", "absent"):
                raise BadRequest("action")
            f = label["fields"][idx]
            if action == "correct":
                value = body.get("value")
                if not isinstance(value, str) or not value.strip():
                    raise BadRequest("correct needs a non-empty value (use absent instead)")
            else:
                value = f.get("value") if action == "accept" else None
            f["verified"] = {"action": action, "value": value, "by": self.verifier, "at": now()}
        elif kind == "add":
            name, value = body.get("name"), body.get("value")
            if not isinstance(name, str) or not name or not isinstance(value, str) or not value.strip():
                raise BadRequest("name and value")
            label.setdefault("added_fields", []).append(
                {"name": name, "value": value, "by": self.verifier, "at": now()}
            )
        else:  # doc-level: doc type override or unusable
            if "doc_type" in body:
                label["verified_doc_type"] = str(body["doc_type"])
            if "unusable" in body:
                label["unusable"] = bool(body["unusable"])


def serve(port: int = 8765) -> None:
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"labeling tool on http://127.0.0.1:{port}  (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
