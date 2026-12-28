"""Trains and checks the classifier that says which field a question is about (qa/fields.py).

Checked on what it has not seen: each of the four styles of asking in ways_to_ask.txt by a model
trained on the other three, and the questions the authors of CUAD wrote for their annotators.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace

import numpy as np
import numpy.typing as npt

from paperproof_worker.extract.clauses import CLAUSES
from paperproof_worker.qa import fields
from paperproof_worker.qa.models import Floats, Models
from ppeval import paths
from ppeval.qa import wordings

STRENGTH = 100.0  # 1 / L2 penalty; 30 is too unsure, 300 no better
STEPS = 1500
Array = npt.NDArray[np.float64]
TYPES = ("contract", "invoice", "receipt")

# People also say which document they mean. That must not change what they ask for, so every wording
# is trained a second time with one of these. The companies are invented.
_MENTIONS = {
    "contract": [
        "{q} In the Supply Agreement with Norwell Systems, Inc.",
        "In our contract with Brightline Ltd., {q}",
        "{q} This is about the CONSULTING AGREEMENT between us and Kestrel Corp.",
        "In the License Agreement with Halden Pharma GmbH: {q}",
        "{q} In the DISTRIBUTION AGREEMENT with Tamsin Foods Company Limited.",
        "{q} In the Joint Venture Agreement with Orrin Energy, LLC.",
    ],
    "invoice": [
        "{q} In invoice.",
        "On the bill from Norwell Systems, {q}",
        "{q} I mean the invoice of Tamsin Foods Ltd.",
        "For the invoice to Brightline: {q}",
    ],
    "receipt": ["{q} On the receipt.", "On the receipt from last week, {q}", "{q} At the Orrin market."],
}


@dataclass(frozen=True)
class Asked:
    doc_type: str
    topic: str
    style: int
    text: str


def source() -> str:
    return (paths.repo_root() / "evals" / "qa" / "ways_to_ask.txt").read_text(encoding="utf-8")


def _words(s: str) -> set[str]:
    return set(re.findall(r"\w+", s.lower()))


def load() -> list[Asked]:
    """Without near copies of the wordings that measure the answers (dev and test)."""
    w = wordings(1)  # v2 was written after the training set, by another author
    groups = [v for g in TYPES for v in w[g].values()] + [w["outside"]]
    measured = [_words(t) for v in groups for side in v.values() for t in side]
    out: list[Asked] = []
    kind = topic = ""
    style = 0
    for line in source().splitlines():
        if line.startswith("== "):
            kind = line[3:]
        elif line.startswith("["):
            topic, style = line[1:-1], 0
        elif line and not line.startswith("#"):
            for t in (x.strip() for x in line.split("|")):
                own = _words(t)
                if len(own) <= 3 or all(len(own & m) / len(own | m) < 0.75 for m in measured):
                    out += [Asked(k, topic, style, t) for k in (TYPES if kind == "every" else (kind,))]
            style += 1
    return out


def with_document(asked: list[Asked]) -> list[Asked]:
    out = []
    n = dict.fromkeys(TYPES, 0)  # counted per type: a wording added to one must not change the others
    for a in asked:
        of = _MENTIONS[a.doc_type]
        out += [a, replace(a, text=of[n[a.doc_type] % len(of)].format(q=a.text))]
        n[a.doc_type] += 1
    return out


def fit(x: Floats, topics: list[str]) -> tuple[list[str], Array]:
    """Softmax regression, every topic with the same weight, by Nesterov's gradient method."""
    names = sorted(set(topics))
    n, k = len(topics), len(names)
    y = np.zeros((n, k))
    y[np.arange(n), [names.index(t) for t in topics]] = 1
    share = y @ (1 / y.sum(0)) / k
    z = np.c_[x, np.ones(n)].astype(np.float64)
    penalty = np.ones((z.shape[1], k)) / (STRENGTH * n)
    penalty[-1] = 0
    step = 1 / (0.5 * np.linalg.norm(z * np.sqrt(share)[:, None], 2) ** 2 + 1 / (STRENGTH * n))
    w = ahead = np.zeros((z.shape[1], k))
    t = 1.0
    for _ in range(STEPS):
        p = np.exp(z @ ahead - (z @ ahead).max(1, keepdims=True))
        p /= p.sum(1, keepdims=True)
        new = ahead - step * (z.T @ ((p - y) * share[:, None]) + penalty * ahead)
        t2 = (1 + (1 + 4 * t * t) ** 0.5) / 2
        w, ahead, t = new, new + (t - 1) / t2 * (new - w), t2
    return names, w


def _topic(model: tuple[list[str], Array], question: Floats) -> str | None:
    z = np.append(question, 1) @ model[1]
    p = np.exp(z - z.max())
    i = int(p.argmax())
    name = model[0][i]
    return None if name.startswith("-") or p[i] / p.sum() < fields.MIN_PROBABILITY else name


def cuad_questions() -> list[tuple[str | None, str]]:
    raw = paths.repo_root() / "data" / "raw" / "cuad" / "CUAD_v1" / "CUAD_v1.json"
    if not raw.exists():
        return []
    of = {v: k for k, v in CLAUSES.items()} | {
        "Document Name": "title", "Parties": "parties", "Agreement Date": "signing_date",
        "Effective Date": "effective_date", "Expiration Date": "expiration_date",
        "Governing Law": "governing_law",
    }  # fmt: skip
    out = []
    for q in json.loads(raw.read_text(encoding="utf-8"))["data"][0]["paragraphs"][0]["qas"]:
        m = re.search(r'related to "(.*?)".*?Details: (.*)', q["question"], re.S)
        if m:
            text = re.sub(r"\W*\ufffd\W*", " ", m[2]).strip().split("? ")[0]
            out.append((of.get(m[1]), text))
    return out


def check(asked: list[Asked], models: Models) -> dict[str, dict[str, float]]:
    rows: dict[str, list[tuple[str | None, str | None]]] = {"unseen style": [], "CUAD's questions": []}
    for kind in sorted({a.doc_type for a in asked}):
        mine = [a for a in asked if a.doc_type == kind]
        x = models.embed([a.text for a in mine], query=True)
        for style in range(4):
            seen = np.array([a.style != style for a in mine])
            model = fit(x[seen], [a.topic for a in mine if a.style != style])
            for a, v in zip(mine, x, strict=True):
                if a.style == style:
                    rows["unseen style"].append(
                        (None if a.topic.startswith("-") else a.topic, _topic(model, v))
                    )
        if kind == "contract" and (theirs := cuad_questions()):
            model = fit(x, [a.topic for a in mine])
            for (want, _), v in zip(theirs, models.embed([t for _, t in theirs], query=True), strict=True):
                rows["CUAD's questions"].append((want, _topic(model, v)))
    out = {}
    for name, got in rows.items():
        of_field = [(w, g) for w, g in got if w]
        other = [g for w, g in got if not w]
        if of_field and other:
            out[name] = {
                "about a field": len(of_field),
                "right field": round(sum(w == g for w, g in of_field) / len(of_field), 3),
                "wrong field": round(sum(g not in (None, w) for w, g in of_field) / len(of_field), 3),
                "about something else": len(other),
                "given a field": round(sum(g is not None for g in other) / len(other), 3),
            }
    return out


def train(asked: list[Asked], models: Models) -> None:
    types = {}
    for kind in sorted({a.doc_type for a in asked}):
        mine = [a for a in asked if a.doc_type == kind]
        topics, w = fit(models.embed([a.text for a in mine], query=True), [a.topic for a in mine])
        types[kind] = {"topics": topics, "weights": np.round(w, 3).tolist()}
    sha = hashlib.sha256(source().encode()).hexdigest()
    text = json.dumps(
        {"version": fields.FIELDS_VERSION, "trained_on": sha, "types": types}, separators=(",", ":")
    )
    fields.WEIGHTS.write_text(text + "\n", encoding="utf-8", newline="\n")
