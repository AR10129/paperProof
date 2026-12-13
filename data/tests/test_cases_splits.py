from __future__ import annotations

from pathlib import Path

import jsonschema
import pytest

from ppdata import cases, splits
from ppdata.cases import EvalCase


def mk(doc_id: str, **meta: object) -> EvalCase:
    src = doc_id.split(":")[0]
    return EvalCase(
        doc_id=doc_id,
        source=src,
        doc_type="invoice",
        file_path=f"raw/{doc_id}.pdf",
        sha256="a" * 64,
        ground_truth={"invoice_number": "1", "total_amount": {"amount": "1.00", "currency": "EUR"}},
        gt_quality="gold",
        split="dev",
        meta=dict(meta),
    )


def test_schema_accepts_valid_case(data_root: Path) -> None:
    cases.validate(mk("x:1"))


@pytest.mark.parametrize(
    "gt",
    [
        {"total_amount": {"amount": "1,00"}},  # decimal string with dot only
        {"invoice_date": "05/03/2026"},  # ISO dates only
        {"unknown_field": "x"},  # closed field set
        {"total_amount": {"amount": "1.00", "currency": "eur"}},
    ],
)
def test_schema_rejects_bad_ground_truth(data_root: Path, gt: dict[str, object]) -> None:
    with pytest.raises(jsonschema.ValidationError):
        cases.validate(mk("x:1").model_copy(update={"ground_truth": gt}))


def test_jsonl_roundtrip_and_duplicates(data_root: Path) -> None:
    p = data_root / "cases" / "x.jsonl"
    assert cases.write_jsonl(p, [mk("x:1"), mk("x:2")]) == 2
    assert [c.doc_id for c in cases.read_jsonl(p)] == ["x:1", "x:2"]
    with pytest.raises(ValueError, match="duplicate"):
        cases.write_jsonl(p, [mk("x:1"), mk("x:1")])


def test_assign_rules() -> None:
    assert splits.assign(mk("fcc_holdout:1")) == "real_holdout"
    assert splits.assign(mk("synthetic:a", layout_id="inv_k_ledger")) == "test_unseen_layout"
    assert splits.assign(mk("cord:a", official_split="test")) == "test"
    assert splits.assign(mk("cord:b", official_split="validation")) == "dev"


def test_hash_split_is_stable_and_roughly_80_20() -> None:
    got = [splits.assign(mk(f"cuad:{i}")) for i in range(2000)]
    assert got == [splits.assign(mk(f"cuad:{i}")) for i in range(2000)]
    assert 0.17 < got.count("test") / len(got) < 0.23


def test_group_never_straddles() -> None:
    cs = [mk(f"deepform:{i}", group=f"STATION{i % 7}") for i in range(200)]
    manifest, _ = splits.build(cs, {"docs": {}})
    assert splits.check({"docs": {}}, manifest) == []
    by_group: dict[str, set[str]] = {}
    for d in manifest["docs"].values():
        by_group.setdefault(d["group"], set()).add(d["split"])
    assert all(len(s) == 1 for s in by_group.values())


def test_seen_synthetic_layouts_land_in_dev_and_test() -> None:
    cs = [mk(f"synthetic:inv_a_classic-{i:04d}", layout_id="inv_a_classic") for i in range(100)]
    manifest, _ = splits.build(cs, {"docs": {}})
    assert {d["split"] for d in manifest["docs"].values()} == {"dev", "test"}


def test_existing_assignment_is_kept_and_changes_are_caught() -> None:
    old, _ = splits.build([mk("cuad:1")], {"docs": {}})
    old["docs"]["cuad:1"]["split"] = "test"  # pretend an earlier rule put it in test
    new, updated = splits.build([mk("cuad:1"), mk("cuad:2")], old)
    assert new["docs"]["cuad:1"]["split"] == "test" and updated[0].split == "test"
    moved = {"docs": {**new["docs"], "cuad:1": {**new["docs"]["cuad:1"], "split": "dev"}}}
    assert any("moved" in p for p in splits.check(new, moved))
    assert any("removed" in p for p in splits.check(new, {"docs": {}}))
    with pytest.raises(splits.SplitError):
        splits.build([mk("cuad:1").model_copy(update={"sha256": "b" * 64})], old)


def test_converted_cases_keep_their_committed_split(monkeypatch: pytest.MonkeyPatch) -> None:
    old, _ = splits.build([mk("cuad:1")], {"docs": {}})
    old["docs"]["cuad:1"]["split"] = "test"
    monkeypatch.setattr(splits, "load_manifest", lambda: old)
    known, new = splits.with_known_splits([mk("cuad:1"), mk("cuad:2")])
    assert known.split == "test" and new.split == splits.assign(mk("cuad:2"))
