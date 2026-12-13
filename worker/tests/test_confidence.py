"""Confidence: the signals, the model, the threshold (ADR-0009)."""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pytest

from paperproof_worker.confidence import SCORER_VERSION, decide, load_scorer
from paperproof_worker.confidence.features import (
    ABSENT_FEATURES,
    FEATURES_VERSION,
    VALUE_FEATURES,
    field_features,
    items_confirmed,
)
from paperproof_worker.confidence.model import Scorer, calibrate
from ppeval import confidence as fit
from ppeval.pipeline import ValidatedRules


def block(n: int, text: str, conf: float | None = None, page: int = 1) -> dict[str, Any]:
    return {
        "block_id": f"b{n}",
        "page_no": page,
        "text": text,
        "bbox": [0, 20 * n, 200, 20 * n + 10],
        "ocr_confidence": conf,
        "spans": [],
    }


def make_ir(*blocks: dict[str, Any], kind: str = "native_text") -> dict[str, Any]:
    pages = [{"page_no": p, "page_kind": kind} for p in sorted({b["page_no"] for b in blocks})]
    return {"blocks": list(blocks), "pages": pages}


def money(v: str) -> dict[str, Any]:
    return {"amount": v, "currency": "EUR"}


def found(value: Any, raw: Any, b: dict[str, Any] | None, score: float = 100) -> dict[str, Any]:
    ev = (
        [{"block_id": b["block_id"], "page": b["page_no"], "bbox": b["bbox"], "grounding_score": score}]
        if b
        else []
    )
    return {"value": value, "raw_value": raw, "status": "found", "evidence": ev}


ABSENT = {"value": None, "raw_value": None, "status": "not_found", "evidence": []}


def result(fields: dict[str, Any], flags: list[Any] | None = None, items: Any = ()) -> dict[str, Any]:
    return {"fields": fields, "flags": flags or [], "line_items": list(items)}


def flag(code: str, *fields: str, severity: str = "medium") -> dict[str, Any]:
    return {"code": code, "fields": list(fields), "severity": severity}


def by_field(res: dict[str, Any], ir: dict[str, Any]) -> dict[str, Any]:
    return {r.field: r for r in field_features("invoice", res, ir)}


# ---------------------------------------------------------------- signals


def test_every_row_has_the_features_of_its_kind():
    b = block(1, "Invoice INV-1")
    rows = by_field(result({"invoice_number": found("INV-1", "INV-1", b), "po_number": ABSENT}), make_ir(b))
    assert set(rows["invoice_number"].features) == set(VALUE_FEATURES)
    assert set(rows["po_number"].features) == set(ABSENT_FEATURES)


def test_ocr_confidence_is_that_of_the_words_under_the_box():
    """EDGE_CASES #11: one badly read word counts, a smudge elsewhere on the line does not."""
    b = block(1, "Total 72.00 smudge", conf=0.9)
    b["spans"] = [
        {"bbox": [0, 20, 30, 30], "conf": 0.99},
        {"bbox": [40, 20, 70, 30], "conf": 0.41},
        {"bbox": [150, 20, 190, 30], "conf": 0.05},
    ]
    f = found(money("72.00"), "72.00", b)
    f["evidence"][0]["bbox"] = [0, 20, 75, 30]
    got = by_field(result({"total_amount": f}), make_ir(b, kind="scanned"))["total_amount"].features
    assert (got["ocr_min"], got["ocr_mean"], got["scanned"]) == (0.41, pytest.approx(0.70), 1.0)


def test_a_value_without_evidence_has_the_worst_signals():
    got = by_field(result({"po_number": found("X", "X", None)}), make_ir(block(1, "x")))["po_number"].features
    assert (got["ocr_min"], got["grounding"], got["scanned"]) == (0.0, 0.0, 0.0)


def test_sums_confirm_amounts():
    b = block(1, "x")

    def confirmed(items: Any = (), **amounts: str) -> set[str]:
        fields = {k: found(money(v), v, b) for k, v in amounts.items()}
        rows = by_field(result(fields, items=items), make_ir(b))
        return {k for k, r in rows.items() if r.features["adds_up"]}

    assert confirmed(subtotal="60", tax_total="12", total_amount="72", amount_due="72") == {
        "subtotal",
        "tax_total",
        "total_amount",
        "amount_due",
    }
    assert confirmed(subtotal="60", tax_total="12", total_amount="27") == set()
    # Tax inside the price: subtotal and total agree, and nothing is known about the tax.
    assert confirmed(subtotal="72", tax_total="99", total_amount="72") == {"subtotal", "total_amount"}
    assert confirmed([{"amount": money("40")}, {"amount": money("20")}], subtotal="60") == {"subtotal"}


def test_line_items_count_only_if_every_row_is_readable():
    b = block(1, "x")
    fields = {"subtotal": found(money("60"), "60", b)}
    assert items_confirmed(fields, [{"amount": money("40")}, {"amount": money("20")}])
    assert not items_confirmed(fields, [{"amount": money("60")}, {"amount": None}])
    assert not items_confirmed({}, [{"amount": money("60")}])


# ---------------------------------------------------------------- deciding

FLAT = {
    "features": [],
    "mean": [],
    "scale": [],
    "weights": [],
    "prior_weight": 1.0,
    "prior": {"po_number": -2.0},
    "default_prior": 2.0,
    "bias": 0.0,
    "calibration": {"kind": "platt", "a": 1.0, "b": 0.0},
}
VERSIONS = {"extractor": "rules"}


def scorer(limit: float | None = 0.8) -> Scorer:
    return Scorer(
        {
            "features": FEATURES_VERSION,
            "calibrated_for": VERSIONS,
            "thresholds": {"invoice": limit},
            "groups": {"invoice/value": FLAT, "invoice/absent": FLAT},
        }
    )


B = block(1, "Invoice INV-1")
RESULT = result({"invoice_number": found("INV-1", "INV-1", B), "po_number": ABSENT})


def routes(s: Scorer, res: dict[str, Any] = RESULT, **kw: Any) -> dict[str, tuple[str, list[str]]]:
    rows, _ = decide(s, "invoice", res, make_ir(B), kw.pop("versions", VERSIONS), **kw)
    return {r.field: (r.route, r.reasons) for r in rows}


def test_the_threshold_decides():
    low = ("needs_review", ["LOW_CONFIDENCE"])
    assert routes(scorer()) == {"invoice_number": ("auto_accepted", []), "po_number": low}
    none = ("needs_review", ["NO_THRESHOLD"])
    assert routes(scorer(None)) == {"invoice_number": none, "po_number": none}
    assert routes(scorer(None), threshold=0.0)["po_number"] == ("auto_accepted", [])
    assert routes(scorer(), threshold=0.99)["invoice_number"] == low


def test_other_versions_have_no_confidence():
    for versions in ({"extractor": "llm"}, {}):
        rows, _ = decide(scorer(), "invoice", RESULT, make_ir(B), versions, 0.0)
        assert {(r.confidence, r.route, *r.reasons) for r in rows} == {
            (None, "needs_review", "NOT_CALIBRATED")
        }


def test_a_failed_check_beats_any_confidence():
    res = {**RESULT, "flags": [flag("UNGROUNDED", "invoice_number"), flag("AUTO_RENEWAL", "po_number")]}
    got = routes(scorer(), res, threshold=0.0)
    assert got["invoice_number"] == ("needs_review", ["UNGROUNDED"])
    assert got["po_number"] == ("auto_accepted", [])  # a remark about the deal, not about our reading


def test_what_needs_a_sign_off():
    def sign(res: dict[str, Any]) -> list[str]:
        return decide(scorer(), "invoice", res, make_ir(B), VERSIONS)[1]

    assert sign(RESULT) == []
    assert sign({**RESULT, "flags": [flag("DOC_TYPE_UNCERTAIN", severity="high")]}) == ["DOC_TYPE_UNCERTAIN"]
    # The flag already sends its field to a person.
    assert sign({**RESULT, "flags": [flag("UNGROUNDED", "invoice_number", severity="high")]}) == []
    assert sign({**RESULT, "line_items": [{"amount": money("5")}]}) == ["LINE_ITEMS_UNCONFIRMED"]


def test_calibration_is_monotone_and_bounded():
    cal = {"kind": "isotonic", "x": [0.2, 0.6, 0.9], "y": [0.1, 0.5, 0.95]}
    got = [calibrate(cal, p) for p in (0.0, 0.2, 0.4, 0.6, 0.9, 1.0)]
    assert got == pytest.approx([0.1, 0.1, 0.3, 0.5, 0.95, 0.95])
    assert 0 <= calibrate({"kind": "platt", "a": 1.5, "b": 0.2}, 0.0) < 0.01


# ---------------------------------------------------------------- fitting


def simulated(n_docs: int, seed: int = 0) -> list[fit.Row]:
    """Fields whose chance of being right depends on the OCR confidence alone."""
    rng = np.random.default_rng(seed)
    rows = []
    for d in range(n_docs):
        for name in ("a", "b", "c", "d"):
            q = float(rng.uniform(0.3, 1.0))
            f = dict.fromkeys(VALUE_FEATURES, 0.0) | {"ocr_min": q, "ocr_mean": q}
            rows.append(
                fit.Row(
                    f"d{d}",
                    "sim",
                    "invoice",
                    "scanned",
                    name,
                    "value",
                    bool(rng.uniform() < 1 / (1 + np.exp(-12 * (q - 0.6)))),
                    None,
                    False,
                    "needs_review",
                    f,
                )
            )
    return rows


def test_a_fitted_model_is_calibrated_on_new_documents():
    artifact, report = fit.fit(simulated(400), VERSIONS)
    assert artifact["groups"]["invoice/value"]["calibration"]["kind"] == "isotonic"
    assert report["invoice"]["ece"] < 0.05
    limit = artifact["thresholds"]["invoice"]
    assert limit is not None and report["invoice"]["at_threshold"]["low"] >= fit.TARGET
    s = Scorer(artifact)
    new = simulated(300, seed=9)
    conf = np.array([s.confidence("invoice", r) for r in new])  # type: ignore[arg-type]
    ok = np.array([float(bool(r.ok)) for r in new])
    assert fit.ece(conf, ok) < 0.06
    assert ok[conf >= limit].mean() > 0.97
    # EDGE_CASES #11: worse OCR, lower confidence.
    by_q = sorted(new, key=lambda r: r.features["ocr_min"])
    assert s.confidence("invoice", by_q[0]) < s.confidence("invoice", by_q[-1])  # type: ignore[operator,arg-type]


def test_few_labels_get_platt_scaling_and_no_threshold():
    artifact, _ = fit.fit(simulated(30), VERSIONS)
    assert artifact["groups"]["invoice/value"]["calibration"]["kind"] == "platt"
    assert artifact["thresholds"]["invoice"] is None  # 120 fields cannot prove 98%


def test_the_threshold_needs_the_low_end_of_the_interval():
    assert fit.wilson_low(50, 50) < 0.98 < fit.wilson_low(200, 200)
    ok, conf = np.ones(400), np.linspace(0, 1, 400)
    ok[:40] = 0
    t = fit.pick(fit.curve(conf, ok, np.ones(400, dtype=bool)))
    assert t is not None and 0.09 < t < 0.11
    assert fit.pick(fit.curve(conf, ok, np.zeros(400, dtype=bool))) is None


def test_ece():
    assert fit.ece(np.array([0.9] * 10), np.array([1.0] * 9 + [0.0])) == pytest.approx(0)
    assert fit.ece(np.array([0.9] * 10), np.zeros(10)) == pytest.approx(0.9)
    assert fit.ece(np.array([]), np.array([])) == 0


def test_documents_stay_in_one_fold():
    assert {fit.fold_of(f"doc{i}") for i in range(200)} == set(range(fit.FOLDS))


def test_isotonic_never_claims_certainty():
    cal = fit.isotonic(np.linspace(0, 1, 50), np.ones(50))
    assert max(cal["y"]) < 1 and cal["y"] == sorted(cal["y"])


# ---------------------------------------------------------------- the shipped model


def test_the_shipped_model_fits_the_shipped_rules():
    """Changing a rule changes how often it is right. Fit again: `ppeval confidence --fit`."""
    s = load_scorer()
    assert s.artifact["version"] == SCORER_VERSION
    assert s.fits(ValidatedRules().stage_versions()), "versions changed since the model was fitted"
    for key, g in s.artifact["groups"].items():
        assert g["features"] == list(VALUE_FEATURES if key.endswith("value") else ABSENT_FEATURES)
    json.dumps(s.artifact, allow_nan=False)


def test_fitting_documents_are_unseen():
    """The rules were written while looking at the other dev subsets."""
    from ppeval import paths

    if not paths.subsets_path().exists():
        pytest.skip("evals/ is not in the worker image")
    subsets = json.loads(paths.subsets_path().read_text(encoding="utf-8"))["subsets"]
    assert set(subsets["dev/calibration"]) - {
        d for k in ("dev/ci", "dev/small", "dev/contracts") for d in subsets[k]
    }
    assert all(
        not set(subsets["dev/calibration"]) & set(v) for k, v in subsets.items() if not k.startswith("dev")
    )
