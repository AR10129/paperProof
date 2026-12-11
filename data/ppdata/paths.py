"""Filesystem layout of the data/ directory. Everything except code and manifests is gitignored."""

from __future__ import annotations

import os
from pathlib import Path


def data_dir() -> Path:
    env = os.environ.get("PP_DATA_DIR")
    return Path(env).resolve() if env else Path(__file__).resolve().parents[1]


def repo_root() -> Path:
    return data_dir().parent


def raw_dir() -> Path:
    return data_dir() / "raw"


def cache_dir() -> Path:
    return data_dir() / "cache"


def cases_dir() -> Path:
    return data_dir() / "cases"


def manifests_dir() -> Path:
    return data_dir() / "manifests"


def synthetic_out_dir() -> Path:
    return data_dir() / "synthetic" / "out"


def holdout_dir() -> Path:
    return data_dir() / "real_holdout"


def schemas_dir() -> Path:
    env = os.environ.get("PP_SCHEMAS_DIR")
    return Path(env) if env else repo_root() / "schemas"


def rel(path: Path) -> str:
    """Path relative to data/, forward slashes (the form stored in cases and manifests)."""
    return path.resolve().relative_to(data_dir()).as_posix()


def resolve(relpath: str) -> Path:
    return data_dir() / relpath
