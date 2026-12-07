"""Cheap parser fingerprints for idempotency keys (no heavy imports in the parent)."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

# The single source of adapter versions: the adapters import these, and the
# fingerprint (parse idempotency key + IR path) uses them. Bump one whenever
# that parser's output can change for the same input.
DOCLING_ADAPTER_VERSION = "2"
HEURISTIC_ADAPTER_VERSION = "2"
ADAPTERS = {
    "docling": ("docling", DOCLING_ADAPTER_VERSION),
    "pymupdf-tesseract": ("pymupdf", HEURISTIC_ADAPTER_VERSION),
}


def parser_fingerprint(name: str) -> str:
    if name not in ADAPTERS:
        raise ValueError(f"unknown parser {name!r}")
    pkg, adapter = ADAPTERS[name]
    try:
        v = version(pkg)
    except PackageNotFoundError:
        v = "missing"
    return f"{name}:{pkg}={v}:adapter={adapter}"
