from __future__ import annotations

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty data/ directory; schemas still come from the repository."""
    root = tmp_path / "data"
    root.mkdir()
    monkeypatch.setenv("PP_DATA_DIR", str(root))
    monkeypatch.setenv("PP_SCHEMAS_DIR", str(REPO / "schemas"))
    from ppdata import cases

    cases._validator.cache_clear()
    return root
