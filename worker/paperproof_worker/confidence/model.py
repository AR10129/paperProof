"""Signals -> probability that a field is right -> accept or review (PIPELINE_CONTRACTS §8-9, ADR-0009).

`confidence.v1.json` is fitted by `ppeval confidence --fit`. It is valid only for the extractor
versions it was fitted on: for any other there is no confidence, and every field goes to a person.
"""

from __future__ import annotations

import json
import math
from bisect import bisect_right
from dataclasses import dataclass
from dataclasses import field as dc_field
from functools import cache
from pathlib import Path
from typing import Any

from paperproof_worker.confidence.features import (
    FEATURES_VERSION,
    FeatureRow,
    field_features,
    items_confirmed,
)

SCORER_VERSION = "confidence.v1"
ARTIFACT = Path(__file__).with_name(f"{SCORER_VERSION}.json")


def _sigmoid(z: float) -> float:
    return 1 / (1 + math.exp(-max(-35.0, min(35.0, z))))


def calibrate(cal: dict[str, Any], p: float) -> float:
    if cal["kind"] == "platt":
        z = math.log(max(p, 1e-9) / max(1 - p, 1e-9))
        return _sigmoid(cal["a"] * z + cal["b"])
    # Isotonic, with straight lines between the fitted points.
    x, y = cal["x"], cal["y"]
    i = bisect_right(x, p)
    if i == 0:
        return float(y[0])
    if i == len(x):
        return float(y[-1])
    t = (p - x[i - 1]) / (x[i] - x[i - 1])
    return float(y[i - 1] + t * (y[i] - y[i - 1]))


@dataclass(frozen=True)
class FieldDecision:
    field: str
    confidence: float | None
    route: str  # auto_accepted | needs_review
    reasons: list[str] = dc_field(default_factory=list)  # why a person must look
    features: dict[str, float] = dc_field(default_factory=dict)


@dataclass(frozen=True)
class Scorer:
    artifact: dict[str, Any]

    def fits(self, versions: dict[str, str]) -> bool:
        """Was this fitted on the output of these versions?"""
        want = {**self.artifact["calibrated_for"], "features": self.artifact["features"]}
        have = {**versions, "features": FEATURES_VERSION}
        return all(have.get(k) == v for k, v in want.items())

    def raw(self, doc_type: str, row: FeatureRow) -> float | None:
        g = self.artifact["groups"].get(f"{doc_type}/{row.kind}")
        if g is None:
            return None
        z = g["bias"] + g["prior_weight"] * g["prior"].get(row.field, g["default_prior"])
        for name, mean, scale, w in zip(g["features"], g["mean"], g["scale"], g["weights"], strict=True):
            z += w * (row.features[name] - mean) / scale
        return _sigmoid(z)

    def confidence(self, doc_type: str, row: FeatureRow) -> float | None:
        p = self.raw(doc_type, row)
        if p is None:
            return None
        return round(calibrate(self.artifact["groups"][f"{doc_type}/{row.kind}"]["calibration"], p), 4)

    def threshold(self, doc_type: str, override: float | None = None) -> float | None:
        """None: no threshold reaches the target precision, so nothing is accepted without a person."""
        if override is not None:
            return override
        t = self.artifact["thresholds"].get(doc_type)
        return float(t) if t is not None else None


@cache
def load_scorer() -> Scorer:
    return Scorer(json.loads(ARTIFACT.read_text(encoding="utf-8")))


def decide(
    scorer: Scorer,
    doc_type: str,
    result: dict[str, Any],
    ir: dict[str, Any],
    versions: dict[str, str],
    threshold: float | None = None,
) -> tuple[list[FieldDecision], list[str]]:
    """Per field: confidence and route. Per document: why a person must sign it off, if they must."""
    fits = scorer.fits(versions)
    limit = scorer.threshold(doc_type, threshold)
    out = []
    for row in field_features(doc_type, result, ir):
        c = scorer.confidence(doc_type, row) if fits else None
        reasons = list(row.failed)
        if c is None:
            reasons.append("NOT_CALIBRATED")
        elif limit is None:
            reasons.append("NO_THRESHOLD")
        elif c < limit:
            reasons.append("LOW_CONFIDENCE")
        out.append(
            FieldDecision(row.field, c, "needs_review" if reasons else "auto_accepted", reasons, row.features)
        )

    # High flags about the document rather than one value, and rows that nothing confirms.
    asked = {r for d in out for r in d.reasons}
    sign_off = sorted({f["code"] for f in result["flags"] if f["severity"] == "high"} - asked)
    if result["line_items"] and not items_confirmed(result["fields"], result["line_items"]):
        sign_off.append("LINE_ITEMS_UNCONFIRMED")
    return out, sign_off
