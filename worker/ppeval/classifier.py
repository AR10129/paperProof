"""Fit and score the page classifier.

Trains on `dev` documents that are in no subset, so `dev/small` and `dev/ci` stay a check it has
not seen. Text comes from the PDF text layer or from the dataset's own transcription: the page is
not parsed, because parsing 3,000 documents on a CPU takes days.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterator
from typing import Any

import numpy as np

from paperproof_worker.classify import model
from ppeval import cases, paths

MAX_TRAIN_PAGES = 6  # per document, so long contracts do not outvote everything
L2 = 1e-3


def label_of(c: cases.Case) -> str:
    return c.extraction_type or "other"


def _transcriptions() -> dict[str, str]:
    """doc_id -> text for image datasets that ship their words."""
    import pyarrow.parquet as pq

    out: dict[str, str] = {}
    raw = paths.data_dir() / "raw"
    for split in ("train", "test"):
        t = pq.read_table(raw / "sroie" / f"{split}.parquet")
        for row in t.select(["key", "words"]).to_pylist():
            out[f"sroie:{split}_{row['key']}"] = " ".join(row["words"])
    for split in ("train", "validation", "test"):
        i = 0
        for f in sorted((raw / "cord").glob(f"{split}-*.parquet")):
            for row in pq.read_table(f, columns=["ground_truth"]).to_pylist():
                lines = json.loads(row["ground_truth"])["valid_line"]
                out[f"cord:{split}_{i:04d}"] = "\n".join(
                    " ".join(w["text"] for w in ln["words"]) for ln in lines
                )
                i += 1
    for f in (raw / "funsd" / "dataset").glob("*/annotations/*.json"):
        form = json.loads(f.read_text(encoding="utf-8"))["form"]
        out[f"funsd:{f.stem}"] = "\n".join(x["text"] for x in form)
    return out


def pages_of(c: cases.Case, words: dict[str, str]) -> list[str]:
    path = paths.data_dir() / c.file_path
    if path.suffix.lower() != ".pdf":
        t = words.get(c.doc_id) or words.get(f"{c.source}:{path.stem}")
        return [t] if t else []
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    with pymupdf.open(path) as d:
        return [d[i].get_text() for i in range(min(len(d), MAX_TRAIN_PAGES))]


def training_pages() -> Iterator[tuple[str, str, str]]:
    """(label, source, text) of every usable page."""
    used = {
        d
        for ids in json.loads(paths.subsets_path().read_text(encoding="utf-8"))["subsets"].values()
        for d in ids
    }
    words = _transcriptions()
    for c in cases.all_cases():
        if c.split == "dev" and c.doc_id not in used:
            for text in pages_of(c, words):
                if len(text.split()) >= 5:
                    yield label_of(c), c.source, text


def fit(x: np.ndarray, y: np.ndarray, weight: np.ndarray, steps: int = 3000) -> tuple[np.ndarray, np.ndarray]:
    """Multinomial logistic regression, full-batch gradient descent with momentum. Deterministic."""
    _n, d = x.shape
    k = len(model.LABELS)
    w, b = np.zeros((k, d)), np.zeros(k)
    mw, mb = np.zeros_like(w), np.zeros_like(b)
    target = np.eye(k)[y]
    weight = weight / weight.sum()
    for _ in range(steps):
        z = x @ w.T + b
        p = np.exp(z - z.max(axis=1, keepdims=True))
        p /= p.sum(axis=1, keepdims=True)
        g = (p - target) * weight[:, None]
        mw = 0.9 * mw + g.T @ x + L2 * w
        mb = 0.9 * mb + g.sum(axis=0)
        w -= 0.5 * mw
        b -= 0.5 * mb
    return w, b


def train() -> dict[str, Any]:
    rows = list(training_pages())
    x = np.array([model.features(t) for _, _, t in rows])
    y = np.array([model.LABELS.index(lab) for lab, _, _ in rows])
    # Every source counts equally inside its label, and every label equally.
    per_source = Counter((lab, s) for lab, s, _ in rows)
    sources = Counter(lab for lab, _ in per_source)
    weight = np.array([1 / per_source[(lab, s)] / sources[lab] for lab, s, _ in rows])
    w, b = fit(x, y, weight)
    out = {
        "version": model.CLASSIFIER_VERSION,
        "labels": list(model.LABELS),
        "features": list(model.FEATURES),
        "weights": [[round(float(v), 4) for v in r] for r in w],
        "bias": [round(float(v), 4) for v in b],
    }
    text = json.dumps(out, indent=1) + "\n"
    model.WEIGHTS.write_text(text, encoding="utf-8", newline="\n")
    model._weights.cache_clear()
    acc = float(np.mean((x @ w.T + b).argmax(axis=1) == y))
    return {
        "pages": len(rows),
        "by_source": {f"{a}/{s}": n for (a, s), n in sorted(per_source.items())},
        "train_accuracy": round(acc, 4),
    }


def score_document_types(picked: list[cases.Case], load: Any) -> dict[str, Any]:
    """Document-level accuracy and confusion on parsed IR, plus files wrongly split."""
    from paperproof_worker.classify import classify_document

    confusion: Counter[str] = Counter()
    wrong: list[str] = []
    split: list[str] = []
    for c in picked:
        ir = load(c)["ir"]
        want = label_of(c)
        if ir is None:
            got, n = "unparsed", 1
        else:
            segs = classify_document(ir)[1]
            longest = max(segs, key=lambda s: s.page_end - s.page_start)
            got, n = longest.doc_type, len(segs)
            if got != want:
                wrong.append(f"{c.doc_id}: {want} -> {got} ({longest.confidence:.2f})")
        confusion[f"{want}->{got}"] += 1
        if n > 1:
            split.append(f"{c.doc_id}: {n} parts")
    right = sum(v for k, v in confusion.items() if k.split("->")[0] == k.split("->")[1])
    return {
        "documents": len(picked),
        "accuracy": round(right / max(1, len(picked)), 4),
        "confusion": dict(sorted(confusion.items())),
        "wrong": wrong,
        "split": split,
    }
