"""Many people upload at once: does anything get lost, and how long does it take?

    bash scripts/demo.sh --key-file /tmp/key      # any key with the scope documents:write
    cd worker && uv run python ../scripts/load_test.py /tmp/key --files 100 --clients 20
    cd worker && uv run python ../scripts/load_test.py /tmp/key --files 5 --clients 1 --pages 10 --one-by-one

Clients behave: they wait when they are told to (429, 503 with Retry-After). Every file is different, or
the server would answer with the one it has.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from statistics import quantiles
from typing import Any

sys.path.insert(0, str(Path(__file__).parents[1] / "demo"))
from make_documents import invoice, pdf

END = ("needs_review", "finalized")
WORDS = "Service visit, parts and travel as agreed, see the work report of this day for the details. "


def make(n: int, pages: int) -> bytes:
    tag = uuid.uuid4().hex[:8]
    first = invoice(
        f"Load Test Supplies {tag} Ltd.", "1 Queue Street, Lowmere, TX 75001", "Quillmoor Foods LLC",
        [("Invoice number", f"LT-{n}-{tag}"), ("Invoice date", "October 6, 2026")],
        [("Copy paper A4, box of 5 reams", n % 9 + 1, 31.50), ("Archive boxes", 2, 22.00)],
        "$", ("Sales tax 8.25%", 0.0825),
    )  # fmt: skip
    more = [
        f"<h2>Work report {tag}, sheet {p}</h2>" + "".join(f"<p>{i}. {WORDS * 2}</p>" for i in range(1, 16))
        for p in range(2, pages + 1)
    ]
    return pdf([first, *more])


class Client:
    def __init__(self, base: str, key: str):
        self.base, self.key, self.codes, self.lock = base, key, Counter[int](), threading.Lock()

    def call(self, path: str, data: bytes | None = None, kind: str = "") -> tuple[float, Any]:
        """Seconds of the answer that counted, and the answer. Waits and repeats when asked to."""
        for _ in range(200):
            req = urllib.request.Request(self.base + path, data, {"Authorization": f"Bearer {self.key}"})
            if kind:
                req.add_header("Content-Type", kind)
            start = time.perf_counter()
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    body, code, wait = json.load(r), r.status, 0.0
            except urllib.error.HTTPError as e:
                body, code, wait = None, e.code, float(e.headers.get("Retry-After") or 1)
            took = time.perf_counter() - start
            with self.lock:
                self.codes[code] += 1
            if code in (200, 201):
                return took, body
            if code not in (429, 503):
                raise RuntimeError(f"{path}: {code}")
            time.sleep(wait)
        raise RuntimeError(f"{path}: refused 200 times")

    def upload(self, name: str, data: bytes) -> tuple[float, str]:
        b = uuid.uuid4().hex
        head = f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n\r\n'
        took, body = self.call(
            "/v1/documents",
            head.encode() + data + f"\r\n--{b}--\r\n".encode(),
            f"multipart/form-data; boundary={b}",
        )
        if body["deduplicated"]:
            raise RuntimeError("the server took two different files for one")
        return took, body["document"]["id"]

    def wait(self, docs: set[str], minutes: float) -> dict[str, dict[str, Any]]:
        seen: dict[str, dict[str, Any]] = {}
        stop = time.monotonic() + minutes * 60
        while len(seen) < len(docs) and time.monotonic() < stop:
            time.sleep(2)
            for doc in sorted(docs - set(seen))[:20]:  # the oldest first; ids sort by time
                d = self.call(f"/v1/documents/{doc}")[1]["document"]
                if d["status"] not in END and not d["status"].startswith("failed"):
                    break  # those behind it are not done either
                seen[doc] = d
        return seen


def line(name: str, xs: list[float]) -> None:
    if len(xs) == 1:
        xs = xs * 2
    q = quantiles(xs, n=20, method="inclusive")
    print(f"{name:<34} p50 {q[9]:7.2f} s   p95 {q[18]:7.2f} s   max {max(xs):7.2f} s")


def age(d: dict[str, Any]) -> float:
    at = [datetime.fromisoformat(d[k]) for k in ("created_at", "updated_at")]
    return (at[1] - at[0]).total_seconds()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("key_file", type=Path)
    ap.add_argument("--base", default="http://localhost:8000")
    ap.add_argument("--files", type=int, default=100)
    ap.add_argument("--clients", type=int, default=20)
    ap.add_argument("--pages", type=int, default=1)
    ap.add_argument(
        "--one-by-one", action="store_true", help="wait for each result: the time without a queue"
    )
    ap.add_argument("--minutes", type=float, default=60, help="give up after this")
    a = ap.parse_args()
    files = [make(i, a.pages) for i in range(a.files)]
    c = Client(a.base, a.key_file.read_text().strip())
    start = time.monotonic()
    done: dict[str, dict[str, Any]] = {}
    if a.one_by_one:
        sent = []
        for i, f in enumerate(files):
            sent.append(c.upload(f"load-{i}.pdf", f))
            done |= c.wait({sent[-1][1]}, a.minutes)
    else:
        with ThreadPoolExecutor(a.clients) as pool:
            sent = list(pool.map(lambda x: c.upload(f"load-{x[0]}.pdf", x[1]), enumerate(files)))
        print(f"{a.files} uploads by {a.clients} clients in {time.monotonic() - start:.1f} s")
        done = c.wait({d for _, d in sent}, a.minutes)
    total = time.monotonic() - start
    line("one upload", [t for t, _ in sent])
    if done:
        line("upload to result", [age(d) for d in done.values()])
        pages = sum(d["page_count"] for d in done.values())
        print(
            f"{len(done)} documents, {pages} pages in {total / 60:.1f} min: {pages / total * 60:.1f} pages/min"
        )
    print("answers:", dict(sorted(c.codes.items())))
    print("results:", dict(Counter(d["status"] for d in done.values())))
    lost = a.files - sum(d["status"] in END for d in done.values())
    if lost:
        sys.exit(f"{lost} of {a.files} documents have no result")


if __name__ == "__main__":
    main()
