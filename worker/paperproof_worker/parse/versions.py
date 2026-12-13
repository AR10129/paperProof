"""Cheap parser fingerprints for idempotency keys (no heavy imports in the parent)."""

from __future__ import annotations

import os
from importlib.metadata import PackageNotFoundError, version

# The single source of adapter versions: the adapters import these, and the
# fingerprint (parse idempotency key + IR path) uses them. Bump one whenever
# that parser's output can change for the same input.
DOCLING_ADAPTER_VERSION = "3"  # 3: RapidOCR; no word lost; one block per place
HEURISTIC_ADAPTER_VERSION = "2"
ADAPTERS = {
    "docling": ("docling", DOCLING_ADAPTER_VERSION),
    "pymupdf-tesseract": ("pymupdf", HEURISTIC_ADAPTER_VERSION),
}


TABLE_MODES = ("fast", "accurate")


def docling_table_mode() -> str:
    """TableFormer mode from PP_DOCLING_TABLE_MODE: fast (default, ADR-0019 FCC follow-up) or accurate."""
    mode = os.environ.get("PP_DOCLING_TABLE_MODE", "fast").strip().lower()
    if mode not in TABLE_MODES:
        raise ValueError(f"PP_DOCLING_TABLE_MODE must be fast or accurate, not {mode!r}")
    return mode


def parser_fingerprint(name: str) -> str:
    if name not in ADAPTERS:
        raise ValueError(f"unknown parser {name!r}")
    pkg, adapter = ADAPTERS[name]
    try:
        v = version(pkg)
    except PackageNotFoundError:
        v = "missing"
    fp = f"{name}:{pkg}={v}:adapter={adapter}"
    if name == "docling":
        # The table mode changes output for the same input, so it is part of the key.
        fp += f":tables={docling_table_mode()}"
    return fp
