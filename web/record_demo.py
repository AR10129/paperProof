"""Records what the api answers about the demo documents, for the web page that has no server.

make up && bash scripts/demo.sh --key-file /tmp/key
cd worker && uv run python ../web/record_demo.py /tmp/key
"""

from __future__ import annotations

import io
import json
import os
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

from PIL import Image

BASE = os.environ.get("PP_BASE_URL", "http://localhost:8000")
OUT = Path(__file__).parent / "demo"
MADE_UP = {p.name for p in (Path(__file__).parents[1] / "demo" / "documents").glob("*.pdf")}
QUESTIONS = [
    "Which law governs the maintenance agreement?",
    "How long does the maintenance agreement last?",
    "How can the customer terminate the agreement?",
    "How much insurance must the provider have?",
    "When does the non-disclosure agreement expire?",
    "How long is the warranty on replaced parts?",
    "Who pays for travel expenses?",
]


def main() -> None:
    key = Path(sys.argv[1]).read_text().strip()

    def call(path: str, body: Any = None) -> bytes:
        req = urllib.request.Request(
            BASE + path,
            None if body is None else json.dumps(body).encode(),
            {"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=60) as r:
            return bytes(r.read())

    def get(path: str, body: Any = None) -> Any:
        return json.loads(call(path, body))

    docs = get("/v1/documents?limit=100")["documents"]
    # The page is public: nothing but the made-up documents may get into it.
    if {d["original_filename"] for d in docs} != MADE_UP:
        sys.exit("this tenant has other documents than those in demo/documents: record with a fresh one")
    data: dict[str, Any] = {"documents": [], "results": {}, "queue": get("/v1/review/queue"), "answers": []}
    for n, d in enumerate(docs):
        detail = get(f"/v1/documents/{d['id']}")
        data["documents"].append(detail)
        data["results"][d["id"]] = get(f"/v1/documents/{d['id']}/result")
        for p in detail["pages"]:
            png = call(f"/v1/documents/{d['id']}/pages/{p['page_no']}.png")
            img = Image.open(io.BytesIO(png)).convert("L")
            img.thumbnail((1100, 1600))
            name = OUT / "pages" / f"d{n + 1}-{p['page_no']}.webp"
            name.parent.mkdir(parents=True, exist_ok=True)
            img.save(name, quality=70)
    for q in QUESTIONS:
        a = get("/v1/questions", {"question": q})
        while a["status"] == "pending":
            time.sleep(2)
            a = get(f"/v1/questions/{a['id']}")
        data["answers"].append(a)
        print(f"{q}\n   {a['status']}: {(a['answer'] or '')[:160]}")
    text = json.dumps(data, ensure_ascii=False, indent=1)
    for n, d in enumerate(docs):  # short names, the same in every recording
        text = text.replace(d["id"], f"d{n + 1}")
    (OUT / "data.json").write_text(text + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
