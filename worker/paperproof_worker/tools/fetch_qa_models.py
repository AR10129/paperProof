"""Download the Q&A models (ADR-0025): fixed revisions, checked by SHA-256. Used by the image build.

Usage: python fetch_qa_models.py TARGET_DIR   (standard library only)
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

BASE = "https://huggingface.co"
# target name: (repository, revision, path, sha256)
FILES: dict[str, tuple[str, str, str, str]] = {
    "embed.onnx": (
        "BAAI/bge-small-en-v1.5",
        "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a",
        "onnx/model.onnx",
        "828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35",
    ),
    "tokenizer.json": (
        "BAAI/bge-small-en-v1.5",
        "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a",
        "tokenizer.json",
        "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
    ),
    "rerank.onnx": (
        "cross-encoder/ms-marco-MiniLM-L6-v2",
        "233902d25c440f23af6f7d6e94d2946bac0bee0a",
        "onnx/model.onnx",
        "5d3e70fd0c9ff14b9b5169a51e957b7a9c74897afd0a35ce4bd318150c1d4d4a",
    ),
    "reader.safetensors": (
        "deepset/minilm-uncased-squad2",
        "934656cdda79824eabf503ed56e15c01ddbdbe3f",
        "model.safetensors",
        "240478c7251d5e55be35feb47177054b960259b9328af662ea3cee87ce9755a6",
    ),
}


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def fetch(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for name, (repo, revision, path, want) in FILES.items():
        out = target / name
        if out.exists() and _sha256(out) == want:
            print(f"{name}: present")
            continue
        tmp = out.with_suffix(out.suffix + ".part")
        url = f"{BASE}/{repo}/resolve/{revision}/{path}"
        with urllib.request.urlopen(url, timeout=120) as r, tmp.open("wb") as f:  # noqa: S310
            while chunk := r.read(1 << 20):
                f.write(chunk)
        got = _sha256(tmp)
        if got != want:
            tmp.unlink()
            raise SystemExit(f"{name}: SHA-256 is {got}, expected {want}")
        tmp.replace(out)
        print(f"{name}: {out.stat().st_size} bytes")


if __name__ == "__main__":
    fetch(Path(sys.argv[1]))
