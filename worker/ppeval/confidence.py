"""Fit the confidence model, pick the review threshold, and report how far both can be trusted.

Fitting uses the part of dev/calibration that is in no other subset. The rules were written while
looking at dev/small, dev/ci and dev/contracts, so they are right there more often than elsewhere,
and a model fitted on those would promise too much.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from paperproof_worker.confidence.features import ABSENT_FEATURES, FEATURES_VERSION, VALUE_FEATURES
from paperproof_worker.confidence.model import ARTIFACT, SCORER_VERSION, Scorer, calibrate, decide
from paperproof_worker.normalize import infer_dayfirst
from ppeval import cases, paths
from ppeval.cases import Case
from ppeval.pipeline import ValidatedRules
from ppeval.score import CORRECT, score_clauses, score_document

TARGET = 0.98  # share of accepted fields that must be right
ISOTONIC_MIN = 300  # below this many labelled fields, Platt scaling
FOLDS = 5
BINS = 15
PRIOR_STRENGTH = 10.0
L2 = 1.0
Z95 = 1.959964


@dataclass
class Row:
    doc_id: str
    source: str
    doc_type: str
    page_kind: str
    field: str
    kind: str
    ok: bool | None  # None: the dataset does not label this field
    confidence: float | None
    failed: bool  # a check failed, so it goes to a person whatever the confidence
    route: str
    features: dict[str, float]
    got: str | None = None
    want: str | None = None

    @property
    def group(self) -> str:
        return f"{self.doc_type}/{self.kind}"


@dataclass
class Doc:
    doc_id: str
    source: str
    doc_type: str
    sign_off: list[str]


# ---------------------------------------------------------------- data


def collect(
    todo: Iterable[Case],
    load: Callable[[Case], dict[str, Any]],
    scorer: Scorer,
    threshold: float | None = None,
) -> tuple[list[Row], list[Doc]]:
    """Run the real pipeline code on every document and mark each field right or wrong."""
    ex = ValidatedRules()
    rows: list[Row] = []
    docs: list[Doc] = []
    for c in todo:
        ir, kind = load(c)["ir"], c.extraction_type
        if ir is None or kind is None:  # a parse failure is a failed document, not a wrong field
            continue
        ext, v = ex.run(ir, kind)
        result: dict[str, Any] = {
            "fields": {k: asdict(f) for k, f in v.fields.items()},
            "line_items": v.line_items,
            "flags": [asdict(f) for f in v.flags],
        }
        decisions, sign_off = decide(scorer, kind, result, ir, ex.stage_versions(), threshold)
        dayfirst = infer_dayfirst("\n".join(b["text"] for b in ir["blocks"]))
        fields, _ = score_document(c.source, c.ground_truth, ext, dayfirst)
        scored = {f.field: f for f in [*fields, *score_clauses(c.source, c.ground_truth, ext)]}
        kinds = {p["page_kind"] for p in ir["pages"] if not p["blank"]}
        for d in decisions:
            s = scored.get(d.field)
            rows.append(
                Row(
                    doc_id=c.doc_id,
                    source=c.source,
                    doc_type=kind,
                    page_kind="native" if kinds == {"native_text"} else "scanned",
                    field=d.field,
                    kind="absent" if result["fields"][d.field]["status"] == "not_found" else "value",
                    ok=s.match in CORRECT or s.match == "correct_not_found" if s else None,
                    confidence=d.confidence,
                    failed=bool(set(d.reasons) - {"LOW_CONFIDENCE", "NO_THRESHOLD", "NOT_CALIBRATED"}),
                    route=d.route,
                    features=d.features,
                    got=str(s.predicted)[:200] if s and s.predicted is not None else None,
                    want=str(s.expected)[:200] if s and s.expected is not None else None,
                )
            )
        docs.append(Doc(c.doc_id, c.source, kind, sign_off))
    return rows, docs


# The PDF is an exhibit of two pages; the labels are those of the whole agreement. None of the 63
# labelled texts is in the file, while every other CUAD document here has at least 97% of them.
WRONG_LABELS = {
    "cuad:PlayboyEnterprisesInc_20090220_10-QA_EX-10.2_4091580_EX-10.2_Content_License_Agreement__Ma_0ec4ad16"
}


# Runs out of memory at the parse limit every time, alone on the machine too. In production it is a
# failed document, so no field of it is ever accepted.
UNPARSEABLE = frozenset({"deepform:19b60eb4-eee3-c9b0-3ae7-bbdb19237b25"})


def fitting_cases() -> list[Case]:
    subsets = json.loads(paths.subsets_path().read_text(encoding="utf-8"))["subsets"]
    seen = {d for k in ("dev/ci", "dev/small", "dev/contracts") for d in subsets[k]}
    return [c for c in cases.load_subset("dev", "calibration") if c.doc_id not in seen | WRONG_LABELS]


# ---------------------------------------------------------------- fitting


def _sigmoid(z: np.ndarray) -> np.ndarray:
    out: np.ndarray = 1 / (1 + np.exp(-np.clip(z, -35, 35)))
    return out


def logistic(x: np.ndarray, y: np.ndarray, l2: float = L2) -> np.ndarray:
    """Weights with the bias last, by Newton's method. The bias is not shrunk."""
    a = np.hstack([x, np.ones((len(x), 1))])
    w = np.zeros(a.shape[1])
    reg = np.full(a.shape[1], l2)
    reg[-1] = 1e-6
    for _ in range(50):
        p = _sigmoid(a @ w)
        g = a.T @ (p - y) + reg * w
        h = (a * (p * (1 - p))[:, None]).T @ a + np.diag(reg)
        step = np.linalg.solve(h, g)
        w -= np.clip(step, -5, 5)
        if np.abs(step).max() < 1e-8:
            break
    return w


def _logit(p: float) -> float:
    return float(np.log(p / (1 - p)))


def fit_combiner(rows: list[Row]) -> dict[str, Any]:
    """One logistic model: the signals, plus how often this field is right at all."""
    names = VALUE_FEATURES if rows[0].kind == "value" else ABSENT_FEATURES
    y = np.array([float(bool(r.ok)) for r in rows])
    base = (y.sum() + 1) / (len(y) + 2)
    by_field: dict[str, list[float]] = {}
    for r, t in zip(rows, y, strict=True):
        by_field.setdefault(r.field, []).append(float(t))
    prior = {
        k: _logit((sum(v) + PRIOR_STRENGTH * base) / (len(v) + PRIOR_STRENGTH)) for k, v in by_field.items()
    }
    x = np.array([[r.features[n] for n in names] for r in rows])
    mean, scale = x.mean(axis=0), x.std(axis=0)
    scale[scale < 1e-6] = 1.0
    z = np.hstack([(x - mean) / scale, np.array([[prior[r.field]] for r in rows])])
    w = logistic(z, y)
    return {
        "features": list(names),
        "mean": [round(float(v), 6) for v in mean],
        "scale": [round(float(v), 6) for v in scale],
        "weights": [round(float(v), 6) for v in w[: len(names)]],
        "prior_weight": round(float(w[-2]), 6),
        "bias": round(float(w[-1]), 6),
        "prior": {k: round(v, 4) for k, v in sorted(prior.items())},
        "default_prior": round(_logit(base), 4),
        "n": len(rows),
    }


def raw_scores(model: dict[str, Any], rows: list[Row]) -> np.ndarray:
    x = np.array([[r.features[n] for n in model["features"]] for r in rows])
    z = (x - np.array(model["mean"])) / np.array(model["scale"]) @ np.array(model["weights"])
    prior = np.array([model["prior"].get(r.field, model["default_prior"]) for r in rows])
    return _sigmoid(z + model["prior_weight"] * prior + model["bias"])


def isotonic(p: np.ndarray, y: np.ndarray) -> dict[str, Any]:
    """Pool adjacent violators. Each pool is one point: its mean score and its share of right ones."""
    order = np.argsort(p, kind="stable")
    pools: list[list[float]] = []  # sum of scores, sum of labels, count
    for a, b in zip(p[order], y[order], strict=True):
        pools.append([float(a), float(b), 1.0])
        while len(pools) > 1 and pools[-2][1] / pools[-2][2] >= pools[-1][1] / pools[-1][2]:
            s, t, n = pools.pop()
            pools[-1] = [pools[-1][0] + s, pools[-1][1] + t, pools[-1][2] + n]
    # No pool may claim certainty: (right + 1) / (n + 2) is what n observations support.
    return {
        "kind": "isotonic",
        "x": [round(s / n, 6) for s, _, n in pools],
        "y": [round(float(v), 4) for v in np.maximum.accumulate([(t + 1) / (n + 2) for _, t, n in pools])],
    }


def platt(p: np.ndarray, y: np.ndarray) -> dict[str, Any]:
    z = np.log(np.clip(p, 1e-9, 1) / np.clip(1 - p, 1e-9, 1))
    a, b = logistic(z[:, None], y, l2=1e-3)
    return {"kind": "platt", "a": round(float(a), 6), "b": round(float(b), 6)}


def fold_of(doc_id: str) -> int:
    """By document: two fields of one page must not be on both sides."""
    return int(hashlib.sha256(f"confidence:{doc_id}".encode()).hexdigest(), 16) % FOLDS


def _calibrator(p: np.ndarray, y: np.ndarray) -> dict[str, Any]:
    return isotonic(p, y) if len(y) >= ISOTONIC_MIN else platt(p, y)


def fit_group(rows: list[Row]) -> tuple[dict[str, Any], np.ndarray]:
    """The model, and for every row the confidence it gets from models that never saw its document."""
    y = np.array([float(bool(r.ok)) for r in rows])
    fold = np.array([fold_of(r.doc_id) for r in rows])
    raw = np.zeros(len(rows))
    for k in range(FOLDS):
        test = fold == k
        if test.any():
            m = fit_combiner([r for r, t in zip(rows, test, strict=True) if not t])
            raw[test] = raw_scores(m, [r for r, t in zip(rows, test, strict=True) if t])
    held_out = np.zeros(len(rows))
    for k in range(FOLDS):
        test = fold == k
        cal = _calibrator(raw[~test], y[~test])
        held_out[test] = [calibrate(cal, float(p)) for p in raw[test]]
    return {**fit_combiner(rows), "calibration": _calibrator(raw, y)}, held_out


# ---------------------------------------------------------------- threshold


def wilson_low(right: int, n: int) -> float:
    """Lower end of the 95% interval for a share of `right` in `n`."""
    if n == 0:
        return 0.0
    p = right / n
    mid = p + Z95**2 / (2 * n)
    half = Z95 * float(np.sqrt(p * (1 - p) / n + Z95**2 / (4 * n * n)))
    return (mid - half) / (1 + Z95**2 / n)


def curve(conf: np.ndarray, ok: np.ndarray, allowed: np.ndarray) -> list[dict[str, Any]]:
    """For each threshold: what share goes to a person and how many accepted fields are wrong.

    `allowed`: fields without a failed check. The others go to a person at any threshold.
    """
    out = []
    for t in sorted({round(float(c), 4) for c in conf[allowed]}):
        take = allowed & (conf >= t)
        n, right = int(take.sum()), int(ok[take].sum())
        out.append(
            {
                "threshold": t,
                "accepted": n,
                "review_rate": round(1 - n / len(conf), 4),
                "precision": round(right / n, 4) if n else None,
                "low": round(wilson_low(right, n), 4),
            }
        )
    return out


def pick(points: list[dict[str, Any]], target: float = TARGET) -> float | None:
    """The lowest threshold at which even the low end of the interval meets the target, or None."""
    return next((float(p["threshold"]) for p in points if p["low"] >= target), None)


def ece(conf: np.ndarray, ok: np.ndarray) -> float:
    if not len(conf):
        return 0.0
    bins = np.minimum((conf * BINS).astype(int), BINS - 1)
    gaps = [abs(conf[bins == b].mean() - ok[bins == b].mean()) * (bins == b).sum() for b in set(bins)]
    return float(sum(gaps) / len(conf))


def fit(rows: list[Row], versions: dict[str, str]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(artifact, held-out numbers)"""
    rows = [r for r in rows if r.ok is not None]
    groups: dict[str, Any] = {}
    conf = np.zeros(len(rows))
    index: dict[str, list[int]] = {}
    for i, r in enumerate(rows):
        index.setdefault(r.group, []).append(i)
    for g, idx in sorted(index.items()):
        groups[g], held_out = fit_group([rows[i] for i in idx])
        conf[idx] = held_out
    ok = np.array([float(bool(r.ok)) for r in rows])
    allowed = np.array([not r.failed for r in rows])
    thresholds: dict[str, float | None] = {}
    report: dict[str, Any] = {}
    for t in sorted({r.doc_type for r in rows}):
        sel = np.array([r.doc_type == t for r in rows])
        points = curve(conf[sel], ok[sel], allowed[sel])
        thresholds[t] = pick(points)
        report[t] = {
            "labelled_fields": int(sel.sum()),
            "documents": len({r.doc_id for r, s in zip(rows, sel, strict=True) if s}),
            "accuracy": round(float(ok[sel].mean()), 4),
            "ece": round(ece(conf[sel], ok[sel]), 4),
            "threshold": thresholds[t],
            "at_threshold": next((p for p in points if p["threshold"] == thresholds[t]), None),
            "curve": points,
        }
    artifact = {
        "version": SCORER_VERSION,
        "features": FEATURES_VERSION,
        "calibrated_for": versions,
        "target_precision": TARGET,
        "thresholds": thresholds,
        "groups": groups,
    }
    return artifact, report


def save(artifact: dict[str, Any]) -> None:
    ARTIFACT.write_text(json.dumps(artifact, indent=1) + "\n", encoding="utf-8", newline="\n")


# ---------------------------------------------------------------- report


def measure(rows: list[Row], docs: list[Doc]) -> dict[str, Any]:
    """What the stored result would have been: calibration, precision of accepted fields, review rate."""

    def block(sel: list[Row], of: list[Doc]) -> dict[str, Any]:
        labelled = [r for r in sel if r.ok is not None]
        known = [r for r in labelled if r.confidence is not None]
        taken = [r for r in labelled if r.route == "auto_accepted"]
        values = [r for r in taken if r.kind == "value"]
        wrong = {r.doc_id for r in labelled if not r.ok}
        review = {r.doc_id for r in sel if r.route != "auto_accepted"}
        untouched = [d for d in of if not d.sign_off and d.doc_id not in review]
        right = sum(bool(r.ok) for r in taken)
        return {
            "documents": len(of),
            "labelled_fields": len(labelled),
            "accuracy": _share(sum(bool(r.ok) for r in labelled), len(labelled)),
            "ece": round(
                ece(
                    np.array([r.confidence for r in known], dtype=float),
                    np.array([float(bool(r.ok)) for r in known]),
                ),
                4,
            ),
            "accepted": len(taken),
            "accepted_precision": _share(right, len(taken)),
            "accepted_precision_low": round(wilson_low(right, len(taken)), 4) if taken else None,
            "accepted_values": len(values),
            "accepted_value_precision": _share(sum(bool(r.ok) for r in values), len(values)),
            "review_rate": _share(len(sel) - sum(r.route == "auto_accepted" for r in sel), len(sel)),
            "no_review_documents": len(untouched),
            "straight_through": _share(sum(d.doc_id not in wrong for d in untouched), len(of)),
        }

    out = {"all": block(rows, docs)}
    for key in ("doc_type", "source"):
        for v in sorted({getattr(d, key) for d in docs}):
            out[f"{key}={v}"] = block(
                [r for r in rows if getattr(r, key) == v], [d for d in docs if getattr(d, key) == v]
            )
    for v in sorted({r.page_kind for r in rows}):
        ids = {r.doc_id for r in rows if r.page_kind == v}
        out[f"pages={v}"] = block([r for r in rows if r.page_kind == v], [d for d in docs if d.doc_id in ids])
    return out


def _share(a: int, b: int) -> float | None:
    return round(a / b, 4) if b else None


def reliability(rows: list[Row], bins: int = 10) -> list[dict[str, Any]]:
    known = [r for r in rows if r.ok is not None and r.confidence is not None]
    out = []
    for b in range(bins):
        sel = [r for r in known if min(int((r.confidence or 0) * bins), bins - 1) == b]
        if sel:
            out.append(
                {
                    "from": b / bins,
                    "n": len(sel),
                    "confidence": round(sum(r.confidence or 0 for r in sel) / len(sel), 3),
                    "right": round(sum(bool(r.ok) for r in sel) / len(sel), 3),
                }
            )
    return out


def markdown(name: str, m: dict[str, Any], rel: list[dict[str, Any]]) -> str:
    def pct(v: float | None) -> str:
        return "n/a" if v is None else f"{100 * v:.1f}"

    lines = [
        f"## {name}",
        "",
        "| slice | docs | labelled | right % | ECE % | accepted | accepted right % (95% low) "
        "| accepted values right % | to review % | straight-through % |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for k, b in m.items():
        lines.append(
            f"| {k} | {b['documents']} | {b['labelled_fields']} | {pct(b['accuracy'])} | {pct(b['ece'])} "
            f"| {b['accepted']} | {pct(b['accepted_precision'])} ({pct(b['accepted_precision_low'])}) "
            f"| {pct(b['accepted_value_precision'])} (n={b['accepted_values']}) "
            f"| {pct(b['review_rate'])} | {pct(b['straight_through'])} |"
        )
    lines += ["", "| confidence | fields | mean confidence % | right % |", "|---|---|---|---|"]
    for r in rel:
        hi = f"{r['from'] + 0.1:.1f}"
        row = f"| {r['from']:.1f}-{hi} | {r['n']} | {pct(r['confidence'])} | {pct(r['right'])} |"
        lines.append(row)
    return "\n".join([*lines, ""])
