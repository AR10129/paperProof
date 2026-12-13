"""Fit the clause models on CUAD contracts, and measure them on contracts they have not seen.

Uses `dev` contracts that are in no subset. Thresholds and the reported quality come from five-fold
cross-validation in which all contracts of one company stay together. The text is CUAD's own, not our
parser's output: parsing 400 contracts on a CPU takes a day.
"""

from __future__ import annotations

import hashlib
import json
import re
import zlib
from collections import Counter
from typing import Any

import numpy as np

from paperproof_worker.extract import clauses
from ppeval import cases, paths

FOLDS = 5
MIN_DOCS = 5  # an n-gram seen in fewer sentences says nothing
MAX_PHRASES = 80_000
POSITIVE_WEIGHT = 3
L1_ALPHA = 2.0
KEEP = 400  # weights per clause, largest first
ATTRIBUTION = (
    "Weights fitted on the Contract Understanding Atticus Dataset (CUAD) v1, The Atticus Project, "
    "CC BY 4.0, https://zenodo.org/records/4595826"
)


def _key(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def labelled_text() -> dict[str, tuple[str, dict[str, list[tuple[int, int]]]]]:
    """doc_id -> (text, category -> spans), joined to our cases by the PDF's name."""
    raw = json.loads((paths.data_dir() / "raw/cuad/CUAD_v1/CUAD_v1.json").read_text(encoding="utf-8"))
    by_title = {re.sub(r"[^A-Za-z0-9._-]", "_", d["title"]): d for d in raw["data"]}
    out = {}
    for title, d in by_title.items():
        long = f"{title[:90]}_{hashlib.sha256(d['title'].encode()).hexdigest()[:8]}"
        doc_id = "cuad:" + (title if len(title) <= 100 else long)
        p = d["paragraphs"][0]
        spans = {
            q["id"].rsplit("__", 1)[-1]: [
                (a["answer_start"], a["answer_start"] + len(a["text"])) for a in q["answers"]
            ]
            for q in p["qas"]
        }
        out[doc_id] = (p["context"], spans)
    return out


def training_cases() -> list[cases.Case]:
    used = {
        d
        for ids in json.loads(paths.subsets_path().read_text(encoding="utf-8"))["subsets"].values()
        for d in ids
    }
    return [c for c in cases.all_cases() if c.source == "cuad" and c.split == "dev" and c.doc_id not in used]


def text_sentences(text: str) -> list[tuple[int, int, str]]:
    """(start, end, sentence) with offsets into the original text."""
    out = []
    for m in re.finditer(r"(?:(?!\n\s*\n).)+", text, re.S):
        collapsed: list[str] = []
        origin: list[int] = []
        for k, ch in enumerate(m[0]):
            if ch.isspace():
                if not collapsed or collapsed[-1] == " ":
                    continue
                ch = " "
            collapsed.append(ch)
            origin.append(m.start() + k)
        para = "".join(collapsed)
        for a, z in clauses.sentence_spans(para):
            if z - a >= clauses.MIN_CHARS:
                out.append((origin[a], origin[z - 1] + 1, para[a:z]))
    return out


def _fold(doc_id: str) -> int:
    company = re.split(r"[_ ,.]", doc_id.removeprefix("cuad:"))[0].lower()
    return int(hashlib.sha256(company.encode()).hexdigest(), 16) % FOLDS


def _fit(x: Any, y: np.ndarray) -> Any:
    from sklearn.linear_model import LogisticRegression

    return LogisticRegression(
        l1_ratio=1,
        alpha=L1_ALPHA,
        class_weight={0: 1, 1: POSITIVE_WEIGHT},
        max_iter=300,
        solver="liblinear",
        random_state=0,
    ).fit(x, y)


def _vocabulary(sents: list[str]) -> list[str]:
    """The most common phrases. Counted by hash first, so millions of rare ones are never kept."""
    buckets = np.zeros(1 << 22, dtype=np.int32)
    for s in sents:
        for g in clauses.grams(s):
            buckets[zlib.crc32(g.encode()) % len(buckets)] += 1
    counts: Counter[str] = Counter()
    for s in sents:
        counts.update(
            g for g in clauses.grams(s) if buckets[zlib.crc32(g.encode()) % len(buckets)] >= MIN_DOCS
        )
    common = sorted((-n, g) for g, n in counts.items() if n >= MIN_DOCS)[:MAX_PHRASES]
    return sorted(g for _, g in common)


def train() -> dict[str, Any]:
    from sklearn.feature_extraction.text import CountVectorizer

    names = {**clauses.CLAUSES, **clauses.LOCATE}
    texts = labelled_text()
    docs = training_cases()
    sents: list[str] = []
    labels, doc_of = [], []
    present = np.zeros((len(docs), len(names)), dtype=bool)
    for i, c in enumerate(docs):
        text, spans = texts[c.doc_id]
        present[i] = [bool(spans.get(cat)) for cat in names.values()]
        for a, z, s in text_sentences(text):
            sents.append(s)
            doc_of.append(i)
            labels.append(
                [
                    any(min(z, e) - max(a, b) >= 0.5 * min(z - a, e - b) for b, e in spans.get(cat, []))
                    for cat in names.values()
                ]
            )
    y, d = np.array(labels), np.array(doc_of)
    fold = np.array([_fold(c.doc_id) for c in docs])

    # One vocabulary for all folds: which phrases are common says nothing about the labels.
    vocabulary = _vocabulary(sents)
    v = CountVectorizer(
        analyzer=lambda s: sorted(clauses.grams(s)), vocabulary=vocabulary, binary=True, dtype=np.float32
    )
    x = v.transform(sents)
    held_out = np.zeros(y.shape)
    for k in range(FOLDS):
        tr, te = np.flatnonzero(fold[d] != k), np.flatnonzero(fold[d] == k)
        for j in range(len(names)):
            held_out[te, j] = _fit(x[tr], y[tr, j]).predict_proba(x[te])[:, 1]

    out: dict[str, Any] = {"version": clauses.CLAUSES_VERSION, "attribution": ATTRIBUTION, "clauses": {}}
    quality = {}
    for j, (name, category) in enumerate(names.items()):
        q = _threshold(held_out[:, j], y[:, j], d, present[:, j])
        m = _fit(x, y[:, j])
        w = m.coef_[0]
        top = [i for i in np.argsort(-np.abs(w))[:KEEP] if w[i] != 0]
        out["clauses"][name] = {
            "cuad": category,
            "threshold": q["threshold"],
            "bias": round(float(m.intercept_[0]), 4),
            "weights": {str(vocabulary[i]): round(float(w[i]), 4) for i in sorted(top)},
        }
        quality[name] = q
    clauses.WEIGHTS.write_text(
        json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    clauses.models.cache_clear()
    return {"contracts": len(docs), "sentences": len(sents), "cross_validation": quality}


def _threshold(p: np.ndarray, y: np.ndarray, d: np.ndarray, present: np.ndarray) -> dict[str, float]:
    """The cut-off with the best F1 for "does this contract have such a clause"."""
    best = np.zeros(len(present))
    right_place = np.zeros(len(present), dtype=bool)
    for i in range(len(present)):
        rows = np.flatnonzero(d == i)
        if len(rows):
            top = rows[p[rows].argmax()]
            best[i], right_place[i] = p[top], y[top]

    def f1(hit: np.ndarray, said: np.ndarray) -> float:
        return float(2 * hit.sum() / max(1, said.sum() + present.sum()))

    t = max((round(0.1 + 0.05 * k, 2) for k in range(17)), key=lambda t: f1((best >= t) & present, best >= t))
    said = best >= t
    return {
        "threshold": t,
        "contracts_with": int(present.sum()),
        "precision": round(float((said & present).sum() / max(1, said.sum())), 3),
        "recall": round(float((said & present).sum() / max(1, present.sum())), 3),
        "f1": round(f1(said & present, said), 3),
        "f1_right_sentence": round(f1(said & right_place, said), 3),
    }
